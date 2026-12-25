"""Fetch, validate and merge Clash-format subscriptions into one deduped pool."""
from __future__ import annotations

import collections
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from .common import UA, log

SUPPORTED_TYPES = {
    "ss", "ssr", "vmess", "vless", "trojan", "hysteria", "hysteria2",
    "tuic", "wireguard", "socks5", "http", "snell", "ssh", "mieru", "anytls",
}

# Subscription feeds often inject info-only pseudo nodes (traffic left, expiry,
# website, announcement...). mihomo fails to load or health-checks them forever.
INFO_NAME_RE = re.compile(
    r"(剩余流量|到期时间|过期时间|官网|套餐|公告|通知|购买|续费|充值|客服|"
    r"请勿|节点异常|无法使用|距离下次|下次重置|流量重置|重置剩余)"
)


def load_yaml_text(text: str, label: str):
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        log(f"[skip] {label}: YAML parse error: {exc.__class__.__name__}")
        return None


def fetch_text(source: str, timeout: int, proxy: str | None = None, retries: int = 1) -> str:
    """Read one source. Remote URLs are retried once; errors never include the URL."""
    if not source.startswith(("http://", "https://")):
        return Path(source).read_text(encoding="utf-8", errors="replace")
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(source, headers={"User-Agent": UA})
            if proxy:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                )
                resp = opener.open(req, timeout=timeout)
            else:
                resp = urllib.request.urlopen(req, timeout=timeout)
            with resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    assert last is not None
    raise last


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


def read_source_lines(path: str | Path) -> list[str]:
    out: list[str] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def fingerprint(node: dict) -> str:
    """Identity ignoring the display name so renames from other sources dedupe."""
    body = {k: v for k, v in node.items() if k != "name"}
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _port_ok(value) -> bool:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return False
    return 0 < port < 65536


def valid_node(node: dict, drop_re: re.Pattern | None = None,
               supported_types: set[str] | None = None) -> bool:
    if not isinstance(node, dict):
        return False
    name = str(node.get("name") or "").strip()
    ntype = str(node.get("type") or "").strip().lower()
    if not name or not ntype:
        return False
    if supported_types is not None and ntype not in supported_types:
        return False
    if not str(node.get("server") or "").strip() or not _port_ok(node.get("port")):
        return False
    if drop_re is not None and drop_re.search(name):
        return False
    if INFO_NAME_RE.search(name):
        return False
    return True


def parse_proxies(text: str, label: str) -> list | None:
    data = load_yaml_text(text, label)
    if isinstance(data, dict):
        proxies = data.get("proxies")
    elif isinstance(data, list):
        proxies = data
    else:
        proxies = None
    return proxies if isinstance(proxies, list) else None


def build_pool(sources: list[str], *, timeout: int = 30, drop_re: re.Pattern | None = None,
               supported_types: set[str] | None = SUPPORTED_TYPES, proxy: str | None = None,
               workers: int = 8, retries: int = 1) -> dict:
    """Fetch all sources concurrently, then merge in source order."""
    fetched: list[tuple[str | None, str | None]] = []
    if sources:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(sources)))) as ex:
            fetched = list(ex.map(
                lambda s: _safe_fetch(s, timeout, proxy, retries), sources))

    seen_hash: dict[str, str] = {}
    taken_names: set[str] = set()
    nodes: list[dict] = []
    report: list[dict] = []
    type_counter: collections.Counter = collections.Counter()

    for idx, (source, (text, err)) in enumerate(zip(sources, fetched), 1):
        shown = source_label(source)
        st = {"idx": idx, "source": shown, "fetched": 0, "kept": 0, "duplicate": 0, "skipped": 0}
        if text is None:
            log(f"[source {idx}] {shown}: fetch failed: {err}")
            st["error"] = err or "FetchError"
            report.append(st)
            continue
        proxies = parse_proxies(text, shown)
        if proxies is None:
            log(f"[source {idx}] {shown}: no 'proxies:' list (not a Clash YAML subscription)")
            st["skipped"] = 1
            report.append(st)
            continue
        st["fetched"] = len(proxies)
        for node in proxies:
            if not valid_node(node, drop_re, supported_types):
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
        log(f"[source {idx}] {shown}: got {st['fetched']}, kept {st['kept']}, "
            f"duplicate {st['duplicate']}, skipped {st['skipped']}")
    return {"nodes": nodes, "report": report, "types": type_counter}


def _safe_fetch(source: str, timeout: int, proxy: str | None, retries: int):
    try:
        return fetch_text(source, timeout, proxy=proxy, retries=retries), None
    except Exception as exc:  # noqa: BLE001
        return None, exc.__class__.__name__


def write_pool(out_path: str | Path, stats_path: str | Path, nodes: list[dict],
               report: list[dict], type_counter: collections.Counter) -> None:
    out_path = Path(out_path)
    stats_path = Path(stats_path)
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
        "sources": len(report),
        "proxies": len(nodes),
        "types": dict(type_counter.most_common()),
        "per_source": report,
    }
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
