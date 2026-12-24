#!/usr/bin/env python3
"""Fetch Clash-format subscriptions, merge and dedupe proxies into one pool.

Usage:
    python scripts/build_pool.py --sources sources.txt --out generated/pool.yaml
    python scripts/build_pool.py --source https://example.com/clash.yaml --out generated/pool.yaml

Requires: Python 3.9+ and PyYAML (pip install pyyaml).
Network requests use urllib (stdlib); Windows users can rely on the system proxy.
Output contains node credentials: generated/ is git-ignored, never commit it.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: python -m pip install pyyaml")

UA = "Mozilla/5.0 (redaili builder)"


def log(msg: str) -> None:
    print(msg, flush=True)


def load_yaml_text(text: str, label: str):
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        log(f"[skip] {label}: YAML parse error: {exc.__class__.__name__}")
        return None


def read_source(source: str, timeout: int) -> str:
    if source.startswith(("http://", "https://")):
        req = urllib.request.Request(source, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    return Path(source).read_text(encoding="utf-8", errors="replace")


def source_label(source: str) -> str:
    if source.startswith(("http://", "https://")):
        try:
            parsed = urllib.parse.urlsplit(source)
            host = parsed.hostname or "unknown-host"
        except ValueError:
            return "remote-source"
        try:
            port = f":{parsed.port}" if parsed.port is not None else ""
        except ValueError:
            port = ""
        return f"{parsed.scheme}://{host}{port}"
    return Path(source).name


def read_sources(args) -> list[str]:
    sources: list[str] = []
    for s in args.source or []:
        sources.append(s.strip())
    if args.sources:
        for line in Path(args.sources).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                sources.append(line)
    return [s for s in sources if s]


def fingerprint(node: dict) -> str:
    """Identity of a node ignoring its display name (so renames from different
    sources still dedupe)."""
    body = {k: v for k, v in node.items() if k != "name"}
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", action="append", help="one subscription URL or local YAML file (repeatable)")
    ap.add_argument("--sources", help="text file with one source URL/path per line, # comments allowed")
    ap.add_argument("--out", default="generated/pool.yaml", help="output pool file (default generated/pool.yaml)")
    ap.add_argument("--stats", default=None, help="output stats JSON (default <out without .yaml>.stats.json)")
    ap.add_argument("--timeout", type=int, default=30, help="HTTP timeout seconds")
    ap.add_argument("--drop-name-regex", default=None, help="optional regex: drop nodes whose name matches")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    sources = read_sources(args)
    if not sources:
        ap.error("no sources: pass --source and/or --sources")

    import re
    drop_re = re.compile(args.drop_name_regex) if args.drop_name_regex else None

    seen_hash: dict[str, str] = {}
    taken_names: set[str] = set()
    nodes: list[dict] = []
    report = []
    type_counter = collections.Counter()

    for idx, source in enumerate(sources, 1):
        shown = source_label(source)
        st = {"idx": idx, "source": shown, "fetched": 0, "kept": 0, "duplicate": 0, "skipped": 0}
        try:
            text = read_source(source, args.timeout)
        except Exception as exc:  # noqa: BLE001
            log(f"[source {idx}] {shown}: fetch failed: {exc.__class__.__name__}")
            st["error"] = f"{exc.__class__.__name__}"
            report.append(st)
            continue
        data = load_yaml_text(text, shown)
        if isinstance(data, dict):
            proxies = data.get("proxies")
        elif isinstance(data, list):
            proxies = data
        else:
            proxies = None
        if not isinstance(proxies, list):
            log(f"[source {idx}] {shown}: no 'proxies:' list (not a Clash YAML subscription)")
            st["skipped"] = 1
            report.append(st)
            continue
        st["fetched"] = len(proxies)
        for node in proxies:
            if not isinstance(node, dict) or not str(node.get("name") or "").strip() or not node.get("type"):
                st["skipped"] += 1
                continue
            if drop_re is not None and drop_re.search(str(node.get("name"))):
                st["skipped"] += 1
                continue
            fp = fingerprint(node)
            if fp in seen_hash:
                st["duplicate"] += 1
                continue
            name = str(node.get("name")).strip()
            base, n = name, 2
            while name in taken_names:
                name = f"{base} #{n}"
                n += 1
            taken_names.add(name)
            new_node = dict(node)
            new_node["name"] = name
            seen_hash[fp] = name
            nodes.append(new_node)
            type_counter[str(new_node.get("type"))] += 1
            st["kept"] += 1
        report.append(st)
        log(f"[source {idx}] {shown}: got {st['fetched']}, kept {st['kept']}, duplicate {st['duplicate']}, skipped {st['skipped']}")

    if not nodes:
        log("no usable proxies found; nothing written")
        return 2

    out_path = Path(args.out)
    stats_path = Path(args.stats) if args.stats else out_path.with_suffix(".stats.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    header = (
        "# redaili merged pool\n"
        f"# generated by build_pool.py at {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        "# WARNING: contains node credentials. Never commit this file.\n"
    )
    body = yaml.safe_dump({"proxies": nodes}, allow_unicode=True, sort_keys=False)
    out_path.write_text(header + body, encoding="utf-8", newline="\n")

    stats = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sources": len(sources),
        "proxies": len(nodes),
        "types": dict(type_counter.most_common()),
        "per_source": report,
    }
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"pool: {len(nodes)} unique proxies -> {out_path}")
    log(f"types: {dict(type_counter.most_common())}")
    log(f"stats -> {stats_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
