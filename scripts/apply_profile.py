#!/usr/bin/env python3
"""Install a freshly ranked profile into Clash Verge and reload mihomo via its API.

Backs up the existing target profile (RxSmart.yaml.bak-<timestamp>) before
replacing it atomically, then calls PUT /configs?force=true over Clash Verge's
named pipe (scripts/mihomo_api.mjs). Restart Clash Verge if reload fails.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from redaili.common import log


def default_profiles_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "io.github.clash-verge-rev.clash-verge-rev" / "profiles"


def install(profile_path: str | Path, profiles_dir: str | Path,
            target: str = "RxSmart.yaml") -> tuple[Path, Path | None]:
    profiles_dir = Path(profiles_dir)
    if not profiles_dir.is_dir():
        raise SystemExit(f"profiles dir not found: {profiles_dir}")
    target_path = profiles_dir / target
    backup_path = None
    if target_path.exists():
        backup_path = profiles_dir / f"{target}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(target_path, backup_path)
    tmp = target_path.with_name(target_path.name + ".tmp")
    shutil.copyfile(profile_path, tmp)
    os.replace(tmp, target_path)
    return target_path, backup_path


def reload_profile(target_path: str | Path, timeout: int = 25) -> tuple[bool, str]:
    node = shutil.which("node")
    if not node:
        return False, "node not found; reload skipped"
    script = Path(__file__).resolve().parent / "mihomo_api.mjs"
    body = json.dumps({"path": str(Path(target_path).resolve())})
    try:
        r = subprocess.run([node, str(script), "PUT", "/configs?force=true", body],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "reload timed out"
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode == 0, out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default="generated/smart-profile.yaml")
    ap.add_argument("--profiles-dir", default=None, help="Clash Verge profiles dir (default %%APPDATA%%/...)")
    ap.add_argument("--target", default="RxSmart.yaml", help="profile file name to replace (default RxSmart.yaml)")
    ap.add_argument("--no-reload", action="store_true")
    args = ap.parse_args()

    profile_path = Path(args.profile)
    if not profile_path.is_file():
        sys.exit(f"profile not found: {profile_path}")
    profiles_dir = Path(args.profiles_dir) if args.profiles_dir else default_profiles_dir()
    target_path, backup_path = install(profile_path, profiles_dir, args.target)
    log(f"installed -> {target_path} (backup: {backup_path.name if backup_path else 'none'})")
    if args.no_reload:
        return 0
    ok, out = reload_profile(target_path)
    log(f"reload: {'ok' if ok else 'FAILED'} {out[:200]}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
