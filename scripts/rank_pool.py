#!/usr/bin/env python3
"""Rank a merged pool and generate a smart profile for Clash Verge Rev.

Design:
  1. a throwaway mihomo instance (separate ports, temp dir) loads the pool;
  2. latency pre-filter -> probes that reach chatgpt.com/robots.txt with HTTP 200;
  3. throughput probe (proof.ovh.net 1MB) + exit IP quality (ip-api.com batch);
  4. score = throughput_KB/s * quality_weight (clean 1.0, hosting 0.75, proxy 0.55);
  5. the top --auto-count nodes (by score) become the ordered members of the
     fallback groups AUTO and AUTO-GPT; all nodes go into TEST;
  6. rules come from config/smart-profile.template.yaml (LAN first, app rules,
     GEOSITE, GEOIP CN direct, MATCH PROXY).

The production Clash Verge instance (usually port 7897/9097) is never touched.
Usage:
    python scripts/rank_pool.py --pool generated/pool.yaml --out generated/smart-profile.yaml
    python scripts/rank_pool.py --pool generated/pool.yaml --dry-run
Requires: Python 3.9+, PyYAML, curl executable, a mihomo binary (--mihomo or found).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: python -m pip install pyyaml")

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_TEMPLATE = REPO / "config" / "smart-profile.template.yaml"
LATENCY_URL = "https://www.gstatic.com/generate_204"
GPT_URL = "https://chatgpt.com/robots.txt"
SPEED_URLS = [
    "https://speed.cloudflare.com/__down?bytes=1048576",
    "https://cachefly.cachefly.net/1mb.test",
]

MIHOMO_CANDIDATES = [
    r"C:\Program Files\Clash Verge\verge-mihomo.exe",
    r"C:\Program Files\Clash Verge\mihomo.exe",
    "verge-mihomo", "mihomo",
]


def log(msg: str) -> None:
    print(msg, flush=True)


def find_mihomo(arg: str | None) -> str:
    if arg:
        return arg
    for cand in MIHOMO_CANDIDATES:
        p = shutil.which(cand) or (cand if Path(cand).is_file() else None)
        if p:
            return p
    sys.exit("mihomo not found; pass --mihomo <path to mihomo/verge-mihomo>")


def find_curl() -> str:
    for name in ("curl.exe", "curl"):
        p = shutil.which(name)
        if p:
            return p
    sys.exit("curl not found in PATH")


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


def group_delay(ctrl: int, group: str, url: str, timeout_ms: int, http_timeout: float) -> dict:
    q = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    code, obj = http_json("GET", f"http://127.0.0.1:{ctrl}/proxies/{urllib.parse.quote(group, safe='')}/delay?{q}", timeout=http_timeout)
    if code != 200 or not isinstance(obj, dict):
        return {}
    out = {}
    for k, v in obj.items():
        try:
            if int(v) > 0:
                out[k] = int(v)
        except (TypeError, ValueError):
            pass
    return out


def node_delay(ctrl: int, name: str, url: str, timeout_ms: int) -> int:
    q = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    code, obj = http_json("GET", f"http://127.0.0.1:{ctrl}/proxies/{urllib.parse.quote(name, safe='')}/delay?{q}", timeout=timeout_ms / 1000 + 8)
    if code == 200 and isinstance(obj, dict):
        try:
            return int(obj.get("delay") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def curl_via(port: int, url: str, out_file: Path | None, max_time: float) -> dict:
    curl = find_curl()
    cmd = [curl, "--proxy", f"http://127.0.0.1:{port}", "-sS", "-L", "--max-time", str(max_time),
           "-o", str(out_file) if out_file else os.devnull, "-w", "%{http_code} %{size_download} %{time_total}", url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=max_time + 8)
    except subprocess.TimeoutExpired:
        return {"code": 0, "size": 0, "time": 0.0}
    parts = (r.stdout or "").strip().split()
    try:
        return {"code": int(parts[0]), "size": int(parts[1]), "time": float(parts[2])}
    except (IndexError, ValueError):
        return {"code": 0, "size": 0, "time": 0.0}


def batch_ip_quality(ips: list[str], port: int) -> dict[str, dict]:
    """ip-api.com batch (free tier, plain HTTP). Try direct first, then via an
    arbitrary current exit. Missing/failed entries get neutral quality."""
    if not ips:
        return {}
    body = json.dumps([{"query": ip} for ip in ips]).encode("utf-8")
    url = "http://ip-api.com/batch?fields=status,query,countryCode,proxy,hosting"
    result = {}
    for proxy in (None, f"http://127.0.0.1:{port}"):
        try:
            curl = find_curl()
            args = [curl, "-sS", "--max-time", "25", "-X", "POST", url, "-H", "Content-Type: application/json",
                    "-H", "Accept: application/json", "--data-binary", "@-"]
            if proxy:
                args[1:1] = ["--proxy", proxy]
            r = subprocess.run(args, input=body.decode("utf-8"), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=35)
            data = json.loads(r.stdout)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("status") == "success" and item.get("query"):
                        result[item["query"]] = item
                if len(result) == len(ips):
                    break
        except Exception:  # noqa: BLE001
            continue
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pool", default="generated/pool.yaml")
    ap.add_argument("--out", default="generated/smart-profile.yaml")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("--mihomo", default=None)
    ap.add_argument("--curl", default=None, help="(reserved; curl is auto-detected)")
    ap.add_argument("--port", type=int, default=17897, help="throwaway mixed port")
    ap.add_argument("--ctrl-port", type=int, default=17898, help="throwaway controller port")
    ap.add_argument("--auto-count", type=int, default=43, help="max nodes in AUTO/AUTO-GPT")
    ap.add_argument("--latency-ms", type=int, default=2500)
    ap.add_argument("--max-probes", type=int, default=80, help="max candidates for ChatGPT/throughput probe")
    ap.add_argument("--min-kbps", type=float, default=20.0)
    ap.add_argument("--dry-run", action="store_true", help="validate inputs and write a profile using pool order (no probes)")
    ap.add_argument("--keep-temp", action="store_true")
    args = ap.parse_args()

    pool_path = Path(args.pool)
    template_path = Path(args.template)
    if not pool_path.is_file():
        sys.exit(f"pool not found: {pool_path}")
    if not template_path.is_file():
        sys.exit(f"template not found: {template_path}")
    pool = yaml.safe_load(pool_path.read_text(encoding="utf-8"))
    tpl = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    proxies = pool.get("proxies") if isinstance(pool, dict) else None
    if not isinstance(proxies, list) or not proxies:
        sys.exit("pool has no proxies list")
    names = [p["name"] for p in proxies]
    log(f"pool: {len(proxies)} proxies; template: {len(tpl.get('rules') or [])} rules")

    ranked: list[dict] = []
    report = []
    proc = None
    tmpdir = Path(tempfile.mkdtemp(prefix="csp-rank-"))

    if args.dry_run:
        ranked = [{"name": n, "score": 0.0, "latency_ms": None, "kbps": None, "tier": "unprobed"} for n in names]
        log("dry-run: skipping probes, AUTO order = pool order")
    else:
        mihomo = find_mihomo(args.mihomo)
        test_cfg = {
            "mode": "rule", "log-level": "warning", "mixed-port": args.port, "allow-lan": False,
            "ipv6": False,
            "external-controller": f"127.0.0.1:{args.ctrl_port}",
            "proxies": proxies,
            "proxy-groups": [{"name": "TEST", "type": "select", "proxies": names}],
            "rules": ["MATCH,TEST"],
        }
        test_cfg_path = tmpdir / "test.yaml"
        test_cfg_path.write_text(yaml.safe_dump(test_cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        log(f"starting throwaway mihomo on mixed :{args.port}, controller :{args.ctrl_port}")
        proc = subprocess.Popen([mihomo, "-d", str(tmpdir), "-f", str(test_cfg_path)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        try:
            if not wait_api(args.ctrl_port, time.time() + 90):
                tail = ""
                if proc.poll() is not None:
                    tail = (proc.stdout.read() or "")[-2000:]
                sys.exit(f"throwaway mihomo API did not come up on :{args.ctrl_port}. {tail}")
            log("measuring latency for all members of TEST (gstatic generate_204)...")
            lat = group_delay(args.ctrl_port, "TEST", LATENCY_URL, args.latency_ms, 300)
            if not lat:
                log("group delay returned nothing; falling back to per-node delay for the first 300 nodes")
                with ThreadPoolExecutor(max_workers=16) as ex:
                    futs = {ex.submit(node_delay, args.ctrl_port, n, LATENCY_URL, args.latency_ms): n for n in names[:300]}
                    for fut in as_completed(futs):
                        try:
                            d = fut.result()
                            if d > 0:
                                lat[futs[fut]] = d
                        except Exception:  # noqa: BLE001
                            pass
            alive = sorted(lat.items(), key=lambda kv: kv[1])[: args.max_probes]
            log(f"latency ok: {len(lat)}, probing top {len(alive)} with ChatGPT 200 + 1MB download + IP quality")

            curl_ok = 0
            for idx, (name, lat_ms) in enumerate(alive, 1):
                http_json("PUT", f"http://127.0.0.1:{args.ctrl_port}/proxies/TEST", {"name": name})
                gpt = curl_via(args.port, GPT_URL, tmpdir / "gpt.txt", 8)
                if gpt["code"] != 200:
                    report.append({"name": name, "latency_ms": lat_ms, "stage": "chatgpt", "code": gpt["code"]})
                    continue
                kbps = 0.0
                for speed_url in SPEED_URLS:
                    speed = curl_via(args.port, speed_url, tmpdir / "speed.bin", 18)
                    if speed["code"] == 200 and speed["size"] > 0 and speed["time"] > 0:
                        kbps = (speed["size"] / 1024.0) / speed["time"]
                        break
                if kbps < args.min_kbps:
                    report.append({"name": name, "latency_ms": lat_ms, "stage": "throughput", "kbps": round(kbps, 1)})
                    continue
                ip_res = curl_via(args.port, "https://api.ipify.org?format=json", tmpdir / "ip.json", 8)
                ip = None
                if ip_res["code"] == 200 and (tmpdir / "ip.json").is_file():
                    try:
                        ip = json.loads((tmpdir / "ip.json").read_text(encoding="utf-8")).get("ip")
                    except Exception:  # noqa: BLE001
                        ip = None
                curl_ok += 1
                ranked.append({"name": name, "latency_ms": lat_ms, "kbps": round(kbps, 1), "ip": ip})
                if idx % 10 == 0 or idx == len(alive):
                    log(f"  probed {idx}/{len(alive)} (chatgpt ok {curl_ok})")

            ips = sorted({r["ip"] for r in ranked if r.get("ip")})
            quality = batch_ip_quality(ips, args.port)
            for r in ranked:
                q = quality.get(r.get("ip") or "", {})
                if q.get("proxy"):
                    tier, weight = "proxy", 0.55
                elif q.get("hosting"):
                    tier, weight = "hosting", 0.75
                else:
                    tier, weight = "clean", 1.0
                r["country"] = q.get("countryCode")
                r["tier"] = tier
                r["score"] = round((r.get("kbps") or 0.0) * weight, 2)
            ranked.sort(key=lambda r: r["score"], reverse=True)
            os.environ.pop("TMPDIR", None)
            clean = [{k: v for k, v in r.items() if k != "ip"} for r in ranked]
            report_path = Path(args.out).with_suffix("").as_posix() + "-report.json"
            Path(report_path).parent.mkdir(parents=True, exist_ok=True)
            Path(report_path).write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                       "ranked": clean, "failures": report[:500]}, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
            log(f"ranked usable: {len(ranked)} -> {report_path}")
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if not args.keep_temp:
                shutil.rmtree(tmpdir, ignore_errors=True)
            else:
                log(f"temp dir kept: {tmpdir}")

    if not ranked:
        log("no usable nodes survived probes; not writing profile")
        return 2
    ordered = [r["name"] for r in ranked]
    auto = ordered[: args.auto_count]
    groups = [
        {"name": "AUTO", "type": "fallback", "proxies": auto, "url": GPT_URL, "interval": 120,
         "timeout": 3000, "lazy": False, "expected-status": "200"},
        {"name": "AUTO-GPT", "type": "fallback", "proxies": auto, "url": GPT_URL, "interval": 120,
         "timeout": 3000, "lazy": False, "expected-status": "200"},
        {"name": "PROXY", "type": "select", "proxies": ["AUTO", "AUTO-GPT", "TEST", "DIRECT"]},
        {"name": "TEST", "type": "select", "proxies": names},
    ]
    profile = {
        "mode": "rule", "mixed-port": 7897, "allow-lan": False, "log-level": "info",
        "ipv6": True, "unified-delay": True, "tcp-concurrent": True,
        "proxies": proxies, "proxy-groups": groups,
        "rules": tpl.get("rules") or [],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# clash-smart-pool generated profile (contains node credentials; do not commit)\n"
                   + yaml.safe_dump(profile, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")
    log(f"profile written: {out} (proxies {len(proxies)}, AUTO/AUTO-GPT {len(auto)}, TEST {len(names)})")
    log(f"AUTO order top3: {auto[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
