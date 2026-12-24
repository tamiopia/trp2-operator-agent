"""The first answer, before the engine is up.

A relay gives a new process only a few seconds to answer its first contract call. Importing the
engine (pydantic, langgraph) can take longer than that on a busy machine, so the poll loop starts
first and answers `describe` here, from the registry files with PyYAML only. Every other call waits
in this holder until the front door is ready, and is then answered in order. Nothing is lost: the
call is already acked, and its own deadline (start_session 60 s) is generous.
"""
from __future__ import annotations

import yaml

from .. import __version__
from ..config import registry_dir

CONTRACT_VERSION = "1"


def _docs(kind: str) -> list[dict]:
    out = []
    for p in sorted((registry_dir() / kind).glob("*.yaml")):
        try:
            d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - a broken file is reported by the engine later
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


_cache: dict | None = None


def fast_describe() -> dict:
    """The same shape as FrontDoor.describe, read without pydantic or the engine."""
    global _cache
    if _cache is None:
        _cache = _build()
    return dict(_cache)


def _build() -> dict:
    owner = (_docs("owner") or [{}])[0]
    products = [d for d in _docs("products") if not d.get("abstract")]
    agents = [d for d in _docs("agents") if not d.get("abstract")]
    models: set[str] = set()
    for a in agents:
        m = a.get("model") or {}
        for spec in [m.get("primary"), *(m.get("fallback") or [])]:
            if spec:
                models.add(str(spec))
    versions = [f"owner:{owner.get('version')}"] + [f"{d.get('id')}:{d.get('version')}" for d in sorted(products, key=lambda x: str(x.get("id")))]
    return {"contract": "operator", "contract_version": CONTRACT_VERSION, "name": "trp2-operator-agent",
            "version": __version__, "agents": sorted(str(a.get("id")) for a in agents),
            "products": sorted(str(d.get("id")) for d in products), "models": sorted(models),
            "registry_versions": ",".join(versions),
            "tools": ["describe", "start_session", "deliver", "status", "stop"]}
