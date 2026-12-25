"""Node selection and scoring: pure functions, no network."""
from __future__ import annotations

import json
import random
from pathlib import Path

QUALITY_WEIGHTS = {"clean": 1.0, "hosting": 0.75, "proxy": 0.55}


def tier_for(quality: dict) -> tuple[str, float]:
    if quality.get("proxy"):
        return "proxy", QUALITY_WEIGHTS["proxy"]
    if quality.get("hosting"):
        return "hosting", QUALITY_WEIGHTS["hosting"]
    return "clean", QUALITY_WEIGHTS["clean"]


def score_for(kbps: float | None, weight: float) -> float:
    return round((kbps or 0.0) * weight, 2)


def load_prev_ranked(report_path: str | Path | None) -> list[dict]:
    """Read a previous *-report.json ranked list; missing/corrupt file -> []."""
    if not report_path:
        return []
    p = Path(report_path)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        ranked = data.get("ranked") if isinstance(data, dict) else None
        return [r for r in ranked if isinstance(r, dict) and r.get("name")] if isinstance(ranked, list) else []
    except Exception:  # noqa: BLE001
        return []


def select_candidates(latency: dict[str, int], prev_ranked: list[dict] | None = None,
                      max_probes: int = 80, seed: int = 42) -> list[tuple[str, int]]:
    """Pick deep-probe candidates: previous winners first (incremental recheck),
    then the lowest-latency half, then a seeded random sample of the rest."""
    if max_probes <= 0:
        return []
    alive = [(str(n), int(ms)) for n, ms in latency.items() if ms and int(ms) > 0]
    by_name = {n: ms for n, ms in alive}
    chosen: list[str] = []
    seen: set[str] = set()

    def add(name: str | None) -> None:
        if name and name in by_name and name not in seen and len(chosen) < max_probes:
            seen.add(name)
            chosen.append(name)

    prev_quota = max(1, max_probes // 3) if prev_ranked else 0
    for r in prev_ranked or []:
        if len(chosen) >= prev_quota:
            break
        add(r.get("name"))

    fast_quota = max_probes // 2
    for name, _ in sorted(alive, key=lambda kv: (kv[1], kv[0]))[:fast_quota]:
        add(name)

    rest = [n for n, _ in alive if n not in seen]
    rng = random.Random(seed)
    rng.shuffle(rest)
    for name in rest:
        add(name)

    return [(n, by_name[n]) for n in chosen]


def select_auto(ranked: list[dict], count: int, per_ip: int = 2) -> list[str]:
    """Ordered fallback members with a per-exit-IP cap (diversity against one IP
    dying); if the cap leaves fewer than count, backfill in score order."""
    ordered = [r for r in ranked if isinstance(r, dict) and r.get("name")]
    picked: list[str] = []
    seen: set[str] = set()
    ip_counts: dict[str, int] = {}
    for r in ordered:
        if len(picked) >= count:
            break
        ip = r.get("ip") or "__unknown__"
        if per_ip > 0 and ip_counts.get(ip, 0) >= per_ip:
            continue
        ip_counts[ip] = ip_counts.get(ip, 0) + 1
        picked.append(r["name"])
        seen.add(r["name"])
    if len(picked) < count:
        for r in ordered:
            if len(picked) >= count:
                break
            if r["name"] not in seen:
                picked.append(r["name"])
                seen.add(r["name"])
    return picked
