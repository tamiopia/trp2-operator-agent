"""Loads the registries from YAML, applies the owner's live changes, and stamps versions.

The files are the truth. Changes the owner makes while a session runs (owner.changed events) are
written to `<data>/registry_overrides.json` as a new version of the entry, so a restart sees them
and every message can record which version it used.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import yaml
from pydantic import ValidationError

from .models import AgentRecord, Owner, Product, Rule


def _merge(base: dict, child: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in child.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _set_path(d: dict, path: str, value) -> None:
    parts = path.split(".")
    for p in parts[:-1]:
        if d.get(p) is None:
            d[p] = {}
        d = d[p]
    d[parts[-1]] = value


class Registry:
    def __init__(self, root: str | Path, overrides_path: str | Path | None = None):
        self.root = Path(root)
        self.overrides_path = Path(overrides_path) if overrides_path else None
        self.errors: list[str] = []
        self.reload()

    # ---- loading -----------------------------------------------------------
    def _overrides(self) -> dict:
        if self.overrides_path and self.overrides_path.exists():
            return json.loads(self.overrides_path.read_text())
        return {"products": {}, "owner": {}, "discovered_rules": [], "history": []}

    def reload(self) -> None:
        self.errors = []
        ov = self._overrides()
        owner_raw = yaml.safe_load((self.root / "owner.yaml").read_text())
        for path, value in ov.get("owner", {}).get("set", {}).items():
            _set_path(owner_raw, path, value)
        owner_raw["version"] = owner_raw["version"] + ov.get("owner", {}).get("bumps", 0)
        self.owner = Owner(**owner_raw)
        for r in ov.get("discovered_rules", []):
            if r.get("status") != "retired":
                self.owner.rules.append(Rule(**r))

        self.products: dict[str, Product] = {}
        self.all_products: dict[str, Product] = {}
        for f in sorted((self.root / "products").glob("*.yaml")):
            try:
                raw = yaml.safe_load(f.read_text())
                pov = ov.get("products", {}).get(raw.get("id"), {})
                for path, value in pov.get("set", {}).items():
                    _set_path(raw, path, value)
                raw["version"] = raw.get("version", 1) + pov.get("bumps", 0)
                p = Product(**raw)
                self.all_products[p.id] = p
                if p.status == "live":
                    self.products[p.id] = p
            except (ValidationError, KeyError, TypeError) as e:  # never read by an agent
                self.errors.append(f"products/{f.name}: {e}")

        raw_agents: dict[str, dict] = {}
        for f in sorted((self.root / "agents").glob("*.yaml")):
            d = yaml.safe_load(f.read_text())
            raw_agents[d["id"]] = d
        self.agents: dict[str, AgentRecord] = {}
        for aid, d in raw_agents.items():
            merged = d
            parent = d.get("extends")
            seen = set()
            while parent and parent not in seen:  # inheritance: an instance changes only what differs
                seen.add(parent)
                if parent not in raw_agents:
                    self.errors.append(f"agents/{aid}: extends unknown {parent}")
                    break
                merged = _merge(raw_agents[parent], merged)
                parent = raw_agents[parent].get("extends")
            merged = dict(merged)
            merged["abstract"] = d.get("abstract", False)
            # an instance's tool list replaces the base's when given (no silent tool inheritance)
            if "tools" in d:
                merged["tools"] = d["tools"]
            try:
                rec = AgentRecord(**merged)
                if not rec.abstract:
                    self.agents[aid] = rec
            except ValidationError as e:
                self.errors.append(f"agents/{aid}: {e}")
        self.templates = {f.stem: f.read_text() for f in sorted((self.root / "templates").glob("*.md"))}

    # ---- owner changes -------------------------------------------------------
    def apply_owner_change(self, target: str, path: str, value, note: str = "", at: str = "") -> str:
        """target is 'owner' or 'product:<id>'. Writes a new version; returns the new version stamp."""
        if not self.overrides_path:
            raise RuntimeError("registry has no overrides file")
        ov = self._overrides()
        if target == "owner":
            slot = ov.setdefault("owner", {})
        elif target.startswith("product:"):
            slot = ov.setdefault("products", {}).setdefault(target.split(":", 1)[1], {})
        else:
            raise ValueError(f"unknown target {target}")
        slot.setdefault("set", {})[path] = value
        slot["bumps"] = slot.get("bumps", 0) + 1
        ov.setdefault("history", []).append({"target": target, "path": path, "value": value, "note": note, "at": at})
        self.overrides_path.write_text(json.dumps(ov, indent=1))
        self.reload()
        return self.version_stamp()

    def add_discovered_rule(self, rule: dict) -> None:
        if not self.overrides_path:
            return
        ov = self._overrides()
        rules = ov.setdefault("discovered_rules", [])
        if any(r["id"] == rule["id"] for r in rules):
            return
        rules.append(rule)
        self.overrides_path.write_text(json.dumps(ov, indent=1))
        self.reload()

    def set_rule_status(self, rule_id: str, status: str) -> None:
        if not self.overrides_path:
            return
        ov = self._overrides()
        for r in ov.get("discovered_rules", []):
            if r["id"] == rule_id:
                r["status"] = status
        self.overrides_path.write_text(json.dumps(ov, indent=1))
        self.reload()

    # ---- lookups ---------------------------------------------------------------
    def version_stamp(self) -> str:
        """Which registry versions a message used (recorded on every send)."""
        parts = [f"owner:{self.owner.version}"] + [f"{p.id}:{p.version}" for p in sorted(self.products.values(), key=lambda p: p.id)]
        return ",".join(parts)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.version_stamp().encode()).hexdigest()[:12]

    def evidence_ids(self, product_id: str) -> set[str]:
        p = self.products.get(product_id)
        return {e.id for e in p.evidence} if p else set()

    def active_rules(self, check: str | None = None) -> list[Rule]:
        return [r for r in self.owner.rules if r.status != "retired" and (check is None or r.check == check)]

    def agent_for(self, event_type: str) -> str | None:
        for a in self.agents.values():
            if event_type in a.triggers:
                return a.id
        return None
