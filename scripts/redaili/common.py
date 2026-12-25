"""Shared constants and small helpers for redaili."""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
REPO = SCRIPTS.parent
DEFAULT_TEMPLATE = REPO / "config" / "smart-profile.template.yaml"
DEFAULT_OUT_DIR = REPO / "generated"
DEFAULT_SOURCES = REPO / "sources.txt"

LATENCY_URL = "https://www.gstatic.com/generate_204"
GPT_URL = "https://chatgpt.com/robots.txt"
SPEED_URLS = [
    "https://speed.cloudflare.com/__down?bytes=1048576",
    "https://cachefly.cachefly.net/1mb.test",
]
UA = "Mozilla/5.0 (redaili builder)"


def log(msg: str) -> None:
    print(msg, flush=True)
