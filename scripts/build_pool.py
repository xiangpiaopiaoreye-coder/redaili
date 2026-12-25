#!/usr/bin/env python3
"""Fetch Clash-format subscriptions, validate, dedupe and merge them into one pool.

Usage:
    python scripts/build_pool.py --sources sources.txt --out generated/pool.yaml
    python scripts/build_pool.py --source https://example.com/clash.yaml --out generated/pool.yaml

Requires: Python 3.9+ and PyYAML (pip install pyyaml).
Sources are fetched concurrently and retried once; info-only pseudo nodes and
unsupported proxy types are dropped before dedupe.
Output contains node credentials: generated/ is git-ignored, never commit it.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from redaili.common import log
from redaili.pool import (SUPPORTED_TYPES, build_pool, read_source_lines,
                          source_label, write_pool)

__all__ = ["source_label"]


def read_sources(args) -> list[str]:
    sources: list[str] = []
    for s in args.source or []:
        sources.append(s.strip())
    if args.sources:
        sources.extend(read_source_lines(args.sources))
    return [s for s in sources if s]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", action="append", help="one subscription URL or local YAML file (repeatable)")
    ap.add_argument("--sources", help="text file with one source URL/path per line, # comments allowed")
    ap.add_argument("--out", default="generated/pool.yaml", help="output pool file (default generated/pool.yaml)")
    ap.add_argument("--stats", default=None, help="output stats JSON (default <out without .yaml>.stats.json)")
    ap.add_argument("--timeout", type=int, default=30, help="HTTP timeout seconds")
    ap.add_argument("--retries", type=int, default=1, help="HTTP retries per source (default 1)")
    ap.add_argument("--workers", type=int, default=8, help="concurrent source fetches (default 8)")
    ap.add_argument("--proxy", default=None, help="optional HTTP proxy for fetching, e.g. http://127.0.0.1:7897")
    ap.add_argument("--drop-name-regex", default=None, help="optional regex: drop nodes whose name matches")
    ap.add_argument("--types", default=None, help="comma-separated allowed proxy types (default: built-in set)")
    ap.add_argument("--all-types", action="store_true", help="do not filter by proxy type")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    sources = read_sources(args)
    if not sources:
        ap.error("no sources: pass --source and/or --sources")

    drop_re = re.compile(args.drop_name_regex) if args.drop_name_regex else None
    if args.all_types:
        types = None
    elif args.types:
        types = {t.strip().lower() for t in args.types.split(",") if t.strip()}
    else:
        types = set(SUPPORTED_TYPES)

    res = build_pool(sources, timeout=args.timeout, drop_re=drop_re, supported_types=types,
                     proxy=args.proxy, workers=args.workers, retries=args.retries)
    nodes = res["nodes"]
    if not nodes:
        log("no usable proxies found; nothing written")
        return 2

    out_path = Path(args.out)
    stats_path = Path(args.stats) if args.stats else out_path.with_suffix(".stats.json")
    write_pool(out_path, stats_path, nodes, res["report"], res["types"])
    log(f"pool: {len(nodes)} unique proxies -> {out_path}")
    log(f"types: {dict(res['types'].most_common())}")
    log(f"stats -> {stats_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
