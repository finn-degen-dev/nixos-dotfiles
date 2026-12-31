#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path

from common import HuntProfile, XDG_CONFIG


BUILTIN_DIR = Path(__file__).resolve().parent
USER_PROFILES_DIR = XDG_CONFIG / "deal-hunter" / "profiles"


def _load_profile_from_file(path: Path) -> HuntProfile | None:
    mod_name = f"deal_hunter_profile_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    profile = getattr(module, "PROFILE", None)
    return profile if isinstance(profile, HuntProfile) else None


def discover_profiles() -> dict[str, HuntProfile]:
    profiles: dict[str, HuntProfile] = {}
    for directory in (BUILTIN_DIR, USER_PROFILES_DIR):
        if not directory.is_dir():
            continue
        for py_file in sorted(directory.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            prof = _load_profile_from_file(py_file)
            if prof is not None:
                profiles[prof.name] = prof
    return profiles


def load_profile(name: str) -> HuntProfile:
    profiles = discover_profiles()
    key = name.strip().lower()
    if key not in profiles:
        available = ", ".join(sorted(profiles)) or "(none)"
        raise KeyError(f"Unknown deal-hunter profile '{name}'. Available: {available}")
    return profiles[key]
