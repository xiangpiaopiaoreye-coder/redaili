"""Throwaway mihomo instance and HTTP/curl probes used for ranking."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

from .common import LATENCY_URL, log

MIHOMO_CANDIDATES = [
    r"C:\Program Files\Clash Verge\verge-mihomo.exe",
    r"C:\Program Files\Clash Verge\mihomo.exe",
    "verge-mihomo", "mihomo",
]


def find_mihomo(arg: str | None) -> str:
    if arg:
        return arg
    for cand in MIHOMO_CANDIDATES:
        p = shutil.which(cand) or (cand if Path(cand).is_file() else None)
        if p:
            return p
    raise SystemExit("mihomo not found; pass --mihomo <path to mihomo/verge-mihomo>")


def find_curl(arg: str | None = None) -> str:
    if arg:
        return arg
    for name in ("curl.exe", "curl"):
        p = shutil.which(name)
        if p:
            return p
    raise SystemExit("curl not found in PATH")


def http_json(method: str, url: str, body: dict | None = None, timeout: float = 30) -> tuple[int, object]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw) if raw else None
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:  # noqa: BLE001
        return 0, repr(e)


def wait_api(ctrl: int, deadline: float) -> bool:
    while time.time() < deadline:
        code, _ = http_json("GET", f"http://127.0.0.1:{ctrl}/version", timeout=2)
        if code == 200:
            return True
        time.sleep(0.5)
    return False


def group_delay(ctrl: int, group: str, url: str = LATENCY_URL, timeout_ms: int = 2500,
                http_timeout: float = 300) -> dict[str, int]:
    q = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    code, obj = http_json("GET", f"http://127.0.0.1:{ctrl}/proxies/"
                          f"{urllib.parse.quote(group, safe='')}/delay?{q}", timeout=http_timeout)
    if code != 200 or not isinstance(obj, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in obj.items():
        try:
            if int(v) > 0:
                out[k] = int(v)
        except (TypeError, ValueError):
            pass
    return out


def node_delay(ctrl: int, name: str, url: str = LATENCY_URL, timeout_ms: int = 2500) -> int:
    q = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    code, obj = http_json("GET", f"http://127.0.0.1:{ctrl}/proxies/"
                          f"{urllib.parse.quote(name, safe='')}/delay?{q}",
                          timeout=timeout_ms / 1000 + 2)
    if code == 200 and isinstance(obj, dict):
        try:
            return int(obj.get("delay") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def curl_via(port: int, url: str, out_file: Path | None, max_time: float,
             curl: str | None = None, method: str = "GET", body: bytes | None = None) -> dict:
    """Return {code, size, time} for one request through the throwaway proxy."""
    curl = curl or find_curl()
    cmd = [curl, "--proxy", f"http://127.0.0.1:{port}", "-sS", "-L", "--max-time", str(max_time),
           "-o", str(out_file) if out_file else os.devnull, "-w", "%{http_code} %{size_download} %{time_total}"]
    if method != "GET":
        cmd += ["-X", method]
    if body is not None:
        cmd += ["--data-binary", "@-"]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, input=body, capture_output=True, timeout=max_time + 8)
        stdout = r.stdout.decode("utf-8", "replace") if r.stdout else ""
    except subprocess.TimeoutExpired:
        return {"code": 0, "size": 0, "time": 0.0}
    parts = stdout.strip().split()
    try:
        return {"code": int(parts[0]), "size": int(parts[1]), "time": float(parts[2])}
    except (IndexError, ValueError):
        return {"code": 0, "size": 0, "time": 0.0}


def batch_ip_quality(ips: list[str], port: int, curl: str | None = None) -> dict[str, dict]:
    """ip-api.com batch (free tier, plain HTTP). Try direct first, then via exit."""
    if not ips:
        return {}
    url = "http://ip-api.com/batch?fields=status,query,countryCode,proxy,hosting"
    result: dict[str, dict] = {}
    curl = curl or find_curl()
    for offset in range(0, len(ips), 100):
        batch = ips[offset:offset + 100]
        body = json.dumps([{"query": ip} for ip in batch]).encode("utf-8")
        for proxy in (None, f"http://127.0.0.1:{port}"):
            try:
                args = [curl, "-sS", "--max-time", "25", "-X", "POST", url,
                        "-H", "Content-Type: application/json", "-H", "Accept: application/json",
                        "--data-binary", "@-"]
                if proxy:
                    args[1:1] = ["--proxy", proxy]
                r = subprocess.run(args, input=body, capture_output=True, timeout=35)
                data = json.loads(r.stdout.decode("utf-8", "replace"))
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("status") == "success" and item.get("query"):
                            result[item["query"]] = item
                    if all(ip in result for ip in batch):
                        break
            except Exception:  # noqa: BLE001
                continue
    return result


class ThrowawayMihomo:
    """A private mihomo on separate ports; never touches the production config."""

    def __init__(self, mihomo: str, proxies: list[dict], names: list[str], *,
                 port: int = 17897, ctrl_port: int = 17898, keep_temp: bool = False,
                 latency_batches: list[list[str]] | None = None):
        self.mihomo = mihomo
        self.proxies = proxies
        self.names = names
        self.port = port
        self.ctrl_port = ctrl_port
        self.keep_temp = keep_temp
        self.latency_batches = latency_batches or []
        self.tmpdir: Path | None = None
        self.proc: subprocess.Popen | None = None
        self._logf = None

    def __enter__(self) -> "ThrowawayMihomo":
        self.tmpdir = Path(tempfile.mkdtemp(prefix="csp-rank-"))
        groups = [{"name": "TEST", "type": "select", "proxies": self.names}]
        for i, batch in enumerate(self.latency_batches):
            groups.append({"name": f"LAT{i}", "type": "select", "proxies": batch})
        test_cfg = {
            "mode": "rule", "log-level": "warning", "mixed-port": self.port, "allow-lan": False,
            "ipv6": False,
            "external-controller": f"127.0.0.1:{self.ctrl_port}",
            "proxies": self.proxies,
            "proxy-groups": groups,
            "rules": ["MATCH,TEST"],
        }
        cfg_path = self.tmpdir / "test.yaml"
        cfg_path.write_text(yaml.safe_dump(test_cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        log(f"starting throwaway mihomo on mixed :{self.port}, controller :{self.ctrl_port}")
        # Write core logs to a file: a PIPE nobody drains can block the child.
        self._logf = open(self.tmpdir / "mihomo.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [self.mihomo, "-d", str(self.tmpdir), "-f", str(cfg_path)],
            stdout=self._logf, stderr=subprocess.STDOUT)
        if not wait_api(self.ctrl_port, time.time() + 90):
            tail = self._log_tail()
            self._stop()
            raise SystemExit(f"throwaway mihomo API did not come up on :{self.ctrl_port}. {tail}")
        return self

    def _log_tail(self, limit: int = 2000) -> str:
        if self.tmpdir is None:
            return ""
        p = self.tmpdir / "mihomo.log"
        try:
            return p.read_text(encoding="utf-8", errors="replace")[-limit:]
        except OSError:
            return ""

    def _stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._logf is not None:
            try:
                self._logf.close()
            except OSError:
                pass
            self._logf = None
        if self.tmpdir is not None:
            if not self.keep_temp:
                shutil.rmtree(self.tmpdir, ignore_errors=True)
            else:
                log(f"temp dir kept: {self.tmpdir}")

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stop()
