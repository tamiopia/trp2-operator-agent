"""Paths and settings from the environment (.env is loaded once, here). No secret is ever logged."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:  # optional: python-dotenv
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
except Exception:  # pragma: no cover
    pass


def data_dir() -> Path:
    p = Path(os.environ.get("OPERATOR_DATA", ROOT / "data"))
    p.mkdir(parents=True, exist_ok=True)
    (p / "traces").mkdir(exist_ok=True)
    return p


def registry_dir() -> Path:
    return Path(os.environ.get("OPERATOR_REGISTRIES", ROOT / "registries"))


def env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def shadow_mode() -> bool:
    """Dry run: everything runs, but outward actions are written to a log, not sent."""
    return env("OPERATOR_SHADOW", "0") in ("1", "true", "yes")
