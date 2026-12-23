"""Command line.

  python -m operator_agent run            relay worker (the agent, connected to Sim Hours or the local test bed)
  python -m operator_agent lint           check the registries
  python -m operator_agent pi-check       one tiny live call per provider whose key is set
  python -m operator_agent status         queue, sends, approvals, cost
  python -m operator_agent why <person>   one prospect's decision timeline from the traces
  python -m operator_agent digest         today's owner digest
  python -m operator_agent export-memory <dir>   write the long-term memory to JSON (memory/ exports)
  python -m operator_agent schemas        write JSON Schemas of the registries to registries/schemas/
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "help"
    if cmd == "run":
        from .frontdoor.relay_worker import main as run
        return run()
    if cmd == "lint":
        from .config import registry_dir
        from .registry import Registry
        from .registry.lint import lint
        reg = Registry(registry_dir())
        probs = lint(reg)
        print(f"registries: owner v{reg.owner.version}, {len(reg.owner.rules)} rules, products {sorted(reg.products)}, agents {sorted(reg.agents)}")
        print("\n".join(f"PROBLEM {p}" for p in probs) or "lint: no problems")
        return 1 if probs else 0
    if cmd == "schemas":
        from .config import registry_dir
        from .registry.models import AgentRecord, Owner, Product
        out = registry_dir() / "schemas"
        out.mkdir(exist_ok=True)
        for name, m in (("owner", Owner), ("product", Product), ("agent", AgentRecord)):
            (out / f"{name}.schema.json").write_text(json.dumps(m.model_json_schema(), indent=1))
        print(f"wrote {out}")
        return 0
    if cmd == "pi-check":
        import os
        from .pi.providers import AnthropicProvider, GroqProvider
        from .pi.schema import action_json_schema
        ok = True
        tests = [("anthropic", AnthropicProvider, os.environ.get("PI_CHECK_ANTHROPIC_MODEL", "claude-opus-5-6")),
                 ("groq", GroqProvider, os.environ.get("PI_CHECK_GROQ_MODEL", "openai/gpt-oss-120b"))]
        for name, cls, model in tests:
            if not cls.available():
                print(f"{name}: no key set, skipped")
                continue
            try:
                out, tin, tout = cls().complete(model, "Return the action JSON only.",
                                                json.dumps({"task": "Propose kind 'none' with note 'pi-check ok'."}),
                                                action_json_schema(), 300, "low")
                print(f"{name}:{model}: OK kind={out.get('kind')} note={out.get('note')!r} tokens={tin}/{tout}")
            except Exception as ex:  # noqa: BLE001
                ok = False
                print(f"{name}:{model}: FAILED {type(ex).__name__}: {ex}")
        return 0 if ok else 1
    from .runtime.engine import Engine
    e = Engine(world=_NoWorld())
    if cmd == "status":
        print(json.dumps(e.status(), indent=1))
        return 0
    if cmd == "why":
        from .observability.why import why
        print(why(e.tracer, argv[1]))
        return 0
    if cmd == "digest":
        print(e.digest_text())
        return 0
    if cmd == "export-memory":
        from pathlib import Path
        out = Path(argv[1] if len(argv) > 1 else "memory/export")
        out.mkdir(parents=True, exist_ok=True)
        dump: dict = {}
        for ns in e.store.list_namespaces(limit=10_000):
            dump[":".join(ns)] = {i.key: i.value for i in e.store.search(ns, limit=10_000)}
        (out / "store.json").write_text(json.dumps(dump, indent=1, default=str))
        (out / "outbox.json").write_text(json.dumps(e.outbox.rows(), indent=1, default=str))
        print(f"wrote {out}/store.json and outbox.json ({len(dump)} namespaces)")
        return 0
    print(__doc__)
    return 0


class _NoWorld:
    def __getattr__(self, name):
        raise RuntimeError("this command does not use the world")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
