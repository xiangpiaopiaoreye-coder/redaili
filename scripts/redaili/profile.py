"""Build the smart Clash profile from ranked nodes and the rules template."""
from __future__ import annotations

from pathlib import Path

import yaml

from .common import GPT_URL


def build_groups(auto_names: list[str], all_names: list[str]) -> list[dict]:
    return [
        {"name": "AUTO", "type": "fallback", "proxies": list(auto_names), "url": GPT_URL,
         "interval": 120, "timeout": 3000, "lazy": False, "expected-status": "200"},
        {"name": "AUTO-GPT", "type": "fallback", "proxies": list(auto_names), "url": GPT_URL,
         "interval": 120, "timeout": 3000, "lazy": False, "expected-status": "200"},
        {"name": "PROXY", "type": "select", "proxies": ["AUTO", "AUTO-GPT", "TEST", "DIRECT"]},
        {"name": "TEST", "type": "select", "proxies": list(all_names)},
    ]


def build_profile(proxies: list[dict], auto_names: list[str], rules: list,
                  mixed_port: int = 7897) -> dict:
    all_names = [p["name"] for p in proxies]
    return {
        "mode": "rule", "mixed-port": mixed_port, "allow-lan": False, "log-level": "info",
        "ipv6": True, "unified-delay": True, "tcp-concurrent": True,
        "proxies": proxies,
        "proxy-groups": build_groups(auto_names, all_names),
        "rules": list(rules or []),
    }


def write_profile(out: str | Path, profile: dict) -> None:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "# redaili generated profile (contains node credentials; do not commit)\n"
        + yaml.safe_dump(profile, allow_unicode=True, sort_keys=False),
        encoding="utf-8", newline="\n")
