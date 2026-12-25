// Minimal mihomo API client for Clash Verge (Windows named pipe or TCP).
// usage: node scripts/mihomo_api.mjs <METHOD> <path> [json-body]
// Reads external-controller-pipe / external-controller / secret from Clash Verge's config.yaml.
// MIHOMO_PIPE overrides the pipe path.
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

function resolveConfig() {
  if (process.env.MIHOMO_PIPE) return { pipe: process.env.MIHOMO_PIPE, tcp: null, secret: '' };
  const base = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming');
  const cfgFile = path.join(base, 'io.github.clash-verge-rev.clash-verge-rev', 'config.yaml');
  const t = fs.readFileSync(cfgFile, 'utf8');
  const get = (key) => {
    const m = new RegExp('^' + key + ':\\s*(.+)$', 'm').exec(t);
    return m ? m[1].trim().replace(/^['"]|['"]$/g, '') : '';
  };
  return { pipe: get('external-controller-pipe'), tcp: get('external-controller'), secret: get('secret') };
}

const cfg = resolveConfig();
const method = (process.argv[2] || 'GET').toUpperCase();
const reqPath = process.argv[3] || '/version';
const body = process.argv[4] || '';
const wantTcp = process.argv[5] === 'tcp';

function dechunk(s) {
  let out = '', i = 0;
  for (;;) {
    const j = s.indexOf('\r\n', i);
    if (j < 0) break;
    const n = parseInt(s.slice(i, j), 16);
    if (isNaN(n) || n === 0) break;
    out += s.slice(j + 2, j + 2 + n);
    i = j + 2 + n + 2;
  }
  return out;
}

let target;
if (wantTcp && cfg.tcp) {
  const [host, port] = cfg.tcp.split(':');
  target = { host: host || '127.0.0.1', port: parseInt(port, 10) };
} else if (cfg.pipe) {
  target = cfg.pipe;
} else if (cfg.tcp) {
  const [host, port] = cfg.tcp.split(':');
  target = { host: host || '127.0.0.1', port: parseInt(port, 10) };
} else {
  console.error('no external-controller-pipe / external-controller found');
  process.exit(2);
}

const sock = net.connect(target);
let chunks = [];
sock.on('connect', () => {
  let req = `${method} ${reqPath} HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer ${cfg.secret}\r\nConnection: close\r\n`;
  if (body) { req += `Content-Type: application/json\r\nContent-Length: ${Buffer.byteLength(body)}\r\n`; }
  req += '\r\n' + body;
  sock.write(req);
});
sock.on('data', (d) => chunks.push(d));
sock.on('end', () => {
  const raw = Buffer.concat(chunks).toString('utf8');
  const i = raw.indexOf('\r\n\r\n');
  const head = i >= 0 ? raw.slice(0, i) : raw;
  let rest = i >= 0 ? raw.slice(i + 4) : '';
  if (/transfer-encoding:\s*chunked/i.test(head)) rest = dechunk(rest);
  const status = head.split('\r\n')[0] || '';
  process.stdout.write(status + '\n' + rest + '\n');
  const code = parseInt(status.split(' ')[1] || '0', 10);
  process.exit(code >= 200 && code < 300 ? 0 : 1);
});
sock.on('error', (e) => { console.error('ERR ' + e.message); process.exit(1); });
