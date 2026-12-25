#!/usr/bin/env python3
"""Rank a merged pool and generate a smart profile for Clash Verge Rev.

Design:
  1. a throwaway mihomo instance (separate ports, temp dir) loads the pool;
  2. latency pre-filter -> candidate selection (previous winners + fastest half
     + seeded random sample, so slow-but-fast-throughput nodes are not missed);
  3. probes that reach chatgpt.com/robots.txt with HTTP 200;
  4. throughput probe (speed.cloudflare.com 1MB, fallback cachefly) + exit IP
     quality (ip-api.com batch); --speed-repeats N takes the worst sample;
  5. score = throughput_KB/s * quality_weight (clean 1.0, hosting 0.75, proxy 0.55);
  6. AUTO/AUTO-GPT take the top --auto-count nodes with a per-exit-IP cap
     (--per-ip, default 2) so one dying exit IP cannot take the whole list;
  7. rules come from config/smart-profile.template.yaml.

The production Clash Verge instance (usually port 7897/9097) is never touched.
Usage:
    python scripts/rank_pool.py --pool generated/pool.yaml --out generated/smart-profile.yaml
    python scripts/rank_pool.py --pool generated/pool.yaml --dry-run
Requires: Python 3.9+, PyYAML, curl executable, a mihomo binary (--mihomo or found).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml

from redaili.common import DEFAULT_TEMPLATE, GPT_URL, LATENCY_URL, SPEED_URLS, log
from redaili.mihomo import (ThrowawayMihomo, batch_ip_quality, curl_via, find_curl,
                            find_mihomo, group_delay, http_json, node_delay)
from redaili.profile import build_profile, write_profile
from redaili.ranking import (load_prev_ranked, score_for, select_auto,
                             select_candidates, tier_for)


def _read_ip_json(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("ip")
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pool", default="generated/pool.yaml")
    ap.add_argument("--out", default="generated/smart-profile.yaml")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("--mihomo", default=None)
    ap.add_argument("--curl", default=None, help="curl executable (default: auto-detect)")
    ap.add_argument("--port", type=int, default=17897, help="throwaway mixed port")
    ap.add_argument("--ctrl-port", type=int, default=17898, help="throwaway controller port")
    ap.add_argument("--auto-count", type=int, default=43, help="max nodes in AUTO/AUTO-GPT")
    ap.add_argument("--per-ip", type=int, default=2, help="max AUTO nodes per exit IP (0 = unlimited)")
    ap.add_argument("--latency-ms", type=int, default=2500)
    ap.add_argument("--delay-workers", type=int, default=48, help="concurrent per-node latency probes")
    ap.add_argument("--max-probes", type=int, default=80, help="max candidates for ChatGPT/throughput probe")
    ap.add_argument("--min-kbps", type=float, default=20.0)
    ap.add_argument("--speed-repeats", type=int, default=1, help="throughput samples per node; worst sample counts")
    ap.add_argument("--seed", type=int, default=42, help="random sample seed for candidate selection")
    ap.add_argument("--prev-report", default=None, help="previous report JSON for incremental recheck (default: alongside --out)")
    ap.add_argument("--mixed-port", type=int, default=7897, help="mixed-port written into the profile")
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

    report_path = Path(args.out).with_suffix("").as_posix() + "-report.json"
    prev_ranked = load_prev_ranked(args.prev_report or report_path)

    ranked: list[dict] = []
    failures: list[dict] = []

    if args.dry_run:
        ranked = [{"name": n, "score": 0.0, "latency_ms": None, "kbps": None, "tier": "unprobed"}
                  for n in names]
        log("dry-run: skipping probes, AUTO order = pool order")
    else:
        mihomo = find_mihomo(args.mihomo)
        curl = find_curl(args.curl)
        with ThrowawayMihomo(mihomo, proxies, names, port=args.port,
                             ctrl_port=args.ctrl_port, keep_temp=args.keep_temp) as inst:
            tmpdir = inst.tmpdir
            # Whole-group delay API 504s on large groups (serial internals), so
            # probe every node individually with a bounded worker pool.
            log(f"measuring latency for all {len(names)} nodes "
                f"({args.delay_workers} workers, gstatic generate_204)...")
            lat: dict[str, int] = {}
            done = 0
            with ThreadPoolExecutor(max_workers=max(1, args.delay_workers)) as ex:
                futs = {ex.submit(node_delay, args.ctrl_port, n, LATENCY_URL, args.latency_ms): n
                        for n in names}
                for fut in as_completed(futs):
                    done += 1
                    try:
                        d = fut.result()
                        if d > 0:
                            lat[futs[fut]] = d
                    except Exception:  # noqa: BLE001
                        pass
                    if done % 500 == 0 or done == len(names):
                        log(f"  latency {done}/{len(names)} (alive {len(lat)})")
            candidates = select_candidates(lat, prev_ranked, args.max_probes, args.seed)
            log(f"latency ok: {len(lat)}, probing {len(candidates)} "
                f"(prev winners {len(prev_ranked)}, fastest half, random sample) "
                f"with ChatGPT 200 + 1MB download + IP quality")

            curl_ok = 0
            for idx, (name, lat_ms) in enumerate(candidates, 1):
                http_json("PUT", f"http://127.0.0.1:{args.ctrl_port}/proxies/TEST", {"name": name})
                gpt = curl_via(args.port, GPT_URL, tmpdir / "gpt.txt", 8, curl=curl)
                if gpt["code"] != 200:
                    failures.append({"name": name, "latency_ms": lat_ms, "stage": "chatgpt", "code": gpt["code"]})
                    continue
                kbps = 0.0
                for _ in range(max(1, args.speed_repeats)):
                    for speed_url in SPEED_URLS:
                        speed = curl_via(args.port, speed_url, tmpdir / "speed.bin", 18, curl=curl)
                        if speed["code"] == 200 and speed["size"] > 0 and speed["time"] > 0:
                            sample = (speed["size"] / 1024.0) / speed["time"]
                            kbps = sample if kbps == 0 else min(kbps, sample)
                            break
                if kbps < args.min_kbps:
                    failures.append({"name": name, "latency_ms": lat_ms, "stage": "throughput",
                                     "kbps": round(kbps, 1)})
                    continue
                ip_res = curl_via(args.port, "https://api.ipify.org?format=json", tmpdir / "ip.json", 8, curl=curl)
                ip = _read_ip_json(tmpdir / "ip.json") if ip_res["code"] == 200 else None
                curl_ok += 1
                ranked.append({"name": name, "latency_ms": lat_ms, "kbps": round(kbps, 1), "ip": ip})
                if idx % 10 == 0 or idx == len(candidates):
                    log(f"  probed {idx}/{len(candidates)} (chatgpt ok {curl_ok})")

            ips = sorted({r["ip"] for r in ranked if r.get("ip")})
            quality = batch_ip_quality(ips, args.port, curl=curl)
            for r in ranked:
                q = quality.get(r.get("ip") or "", {})
                tier, weight = tier_for(q)
                r["country"] = q.get("countryCode")
                r["tier"] = tier
                r["score"] = score_for(r.get("kbps"), weight)
            ranked.sort(key=lambda r: r["score"], reverse=True)
            clean = [{k: v for k, v in r.items() if k != "ip"} for r in ranked]
            Path(report_path).parent.mkdir(parents=True, exist_ok=True)
            Path(report_path).write_text(
                json.dumps({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "ranked": clean, "failures": failures[:500]},
                           ensure_ascii=False, indent=2),
                encoding="utf-8")
            log(f"ranked usable: {len(ranked)} -> {report_path}")

    if not ranked:
        log("no usable nodes survived probes; not writing profile")
        return 2

    per_ip = 0 if args.dry_run else args.per_ip
    auto = select_auto(ranked, args.auto_count, per_ip)
    profile = build_profile(proxies, auto, tpl.get("rules") or [], mixed_port=args.mixed_port)
    write_profile(args.out, profile)
    log(f"profile written: {args.out} (proxies {len(proxies)}, AUTO/AUTO-GPT {len(auto)}, TEST {len(names)})")
    log(f"AUTO order top3: {auto[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
