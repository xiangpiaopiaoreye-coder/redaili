#!/usr/bin/env python3
"""One-command refresh: build pool -> rank -> apply to Clash Verge -> verify.

Usage:
    python scripts/refresh.py                      # uses sources.txt in the repo root
    python scripts/refresh.py --skip-rank --dry-run  # only rebuild the pool
    python scripts/refresh.py --auto-count 60 --max-probes 120 --per-ip 1
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

from redaili.common import DEFAULT_OUT_DIR, DEFAULT_SOURCES, log


def run(cmd: list[str]) -> int:
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd).returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", default=str(DEFAULT_SOURCES))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--pool", default=None)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--target", default="RxSmart.yaml")
    ap.add_argument("--profiles-dir", default=None)
    ap.add_argument("--apply", dest="apply", action="store_true", default=True)
    ap.add_argument("--no-apply", dest="apply", action="store_false")
    ap.add_argument("--no-reload", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--skip-rank", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--auto-count", type=int, default=43)
    ap.add_argument("--per-ip", type=int, default=2)
    ap.add_argument("--max-probes", type=int, default=80)
    ap.add_argument("--min-kbps", type=float, default=20.0)
    ap.add_argument("--speed-repeats", type=int, default=1)
    ap.add_argument("--delay-workers", type=int, default=48)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--proxy", default=None, help="HTTP proxy for fetching sources")
    ap.add_argument("--port", type=int, default=7897, help="production mixed port for verify.ps1")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    pool = Path(args.pool) if args.pool else out_dir / "pool.yaml"
    profile = Path(args.profile) if args.profile else out_dir / "smart-profile.yaml"

    if not args.skip_build:
        cmd = [sys.executable, str(HERE / "build_pool.py"), "--sources", args.sources,
               "--out", str(pool), "--workers", str(args.workers), "--timeout", str(args.timeout)]
        if args.proxy:
            cmd += ["--proxy", args.proxy]
        rc = run(cmd)
        if rc != 0:
            log(f"build_pool failed (exit {rc}); stopping")
            return rc

    if not args.skip_rank:
        cmd = [sys.executable, str(HERE / "rank_pool.py"), "--pool", str(pool),
               "--out", str(profile), "--auto-count", str(args.auto_count),
               "--per-ip", str(args.per_ip), "--max-probes", str(args.max_probes),
               "--min-kbps", str(args.min_kbps), "--speed-repeats", str(args.speed_repeats),
               "--seed", str(args.seed), "--delay-workers", str(args.delay_workers)]
        if args.dry_run:
            cmd.append("--dry-run")
        rc = run(cmd)
        if rc != 0:
            log(f"rank_pool failed (exit {rc}); stopping")
            return rc

    if args.apply and not args.dry_run:
        cmd = [sys.executable, str(HERE / "apply_profile.py"), "--profile", str(profile),
               "--target", args.target]
        if args.profiles_dir:
            cmd += ["--profiles-dir", args.profiles_dir]
        if args.no_reload:
            cmd.append("--no-reload")
        rc = run(cmd)
        if rc != 0:
            log(f"apply_profile failed (exit {rc})")
            return rc

        if not args.no_verify:
            verify = HERE / "verify.ps1"
            if verify.is_file():
                rc = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-File", str(verify), "-Port", str(args.port)])
                if rc != 0:
                    log(f"verify failed (exit {rc})")
                    return rc
            else:
                log("verify.ps1 not found; skipping verification")

    log("refresh done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
