"""Command line.

  python -m operator_agent run            relay worker (the agent, connected to Sim Hours or the local test bed)
  python -m operator_agent lint           check the registries
  python -m operator_agent pi-check       one tiny live call to each Groq model (needs GROQ_API_KEY)
  python -m operator_agent status         queue, sends, approvals, cost
  python -m operator_agent cost           every model call (agent, model, tokens, cost), totals by agent and by model
  python -m operator_agent pnl            profit and loss for the run: pilots booked at registry prices minus model cost
  python -m operator_agent why <person>   one prospect's decision timeline from the traces
  python -m operator_agent report [session_id]   run-report.md for a Sim Hours run (default: the latest); every
                                          step of the run is in OPERATOR_DATA/runs/<session_id>/steps.jsonl
  python -m operator_agent world-tools    the current run's world: its tools/list and which tool the agent uses for each need
  python -m operator_agent digest         today's owner digest
  python -m operator_agent export-memory <dir>   write the long-term memory to JSON (memory/ exports)
  python -m operator_agent schemas        write JSON Schemas of the registries to registries/schemas/
"""
from __future__ import annotations

import json
import sys

from . import config  # noqa: F401  loads .env before any command reads the environment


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
        from .pi.providers import GroqProvider
        from .pi.schema import action_json_schema
        ok = True
        tests = [("groq", GroqProvider, "openai/gpt-oss-120b"), ("groq", GroqProvider, "openai/gpt-oss-20b")]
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
    if cmd == "world-tools":
        from .frontdoor.contract import FrontDoor
        fd = FrontDoor()
        w = fd.engine.world
        if not hasattr(w, "discover"):
            print("this world has no tools/list (sandbox)")
            return 1
        w._want_discovery = False
        w.discover()   # prints the mapping
        from .world.mcp import REQUIRED
        miss = [m for m in w.missing if m in REQUIRED]
        print("MISSING (required): " + ", ".join(miss) if miss else "every required need has a tool")
        return 1 if miss else 0
    if cmd == "report":
        from .config import data_dir
        from .observability.report import write_report
        runs = data_dir() / "runs"
        dirs = sorted(runs.iterdir(), key=lambda p: p.stat().st_mtime) if runs.exists() else []
        if len(argv) > 1:
            dirs = [d for d in dirs if d.name == argv[1] or d.name.startswith(argv[1])]
        if not dirs:
            print(f"no run folder in {runs}" + (f" for {argv[1]}" if len(argv) > 1 else ""))
            return 1
        d = dirs[-1]
        print(write_report(d, d.name))
        print(f"(written to {d / 'run-report.md'})")
        return 0
    from .config import data_dir
    from .runtime.engine import Engine
    base = data_dir()   # the current session's folder, as the running agent uses it
    cur = (base / "current_session").read_text().strip() if (base / "current_session").exists() else ""
    e = Engine(world=_NoWorld(), data=(base / "sessions" / cur) if cur and (base / "sessions" / cur).exists() else base)
    if cmd == "status":
        print(json.dumps(e.status(), indent=1))
        return 0
    if cmd == "cost":
        c = e.cost_report()
        print(f"{'time (wall)':19s}  {'day':10s}  {'agent':12s}  {'model':26s}  {'in':>6s}  {'out':>6s}  {'cost $':>9s}  result")
        import datetime as _dt
        for r in c["calls"]:
            t = _dt.datetime.fromtimestamp(r["at"]).strftime("%Y-%m-%d %H:%M:%S")
            print(f"{t:19s}  {r['vday'] or '':10s}  {r['agent']:12s}  {r['model']:26s}  {r['tokens_in']:>6d}  {r['tokens_out']:>6d}  "
                  f"{r['cost_usd']:>9.6f}  {'ok' if r['ok'] else 'FAILED ' + (r['error'] or '')[:60]}")
        for title, key in (("by agent", "by_agent"), ("by model", "by_model")):
            print(f"\n{title}:")
            for k, g in sorted(c[key].items()):
                print(f"  {k:28s} calls {g['calls']:>4d} (failed {g['failed']})  tokens {g['tokens_in']}/{g['tokens_out']}  ${g['cost_usd']:.6f}")
        t = c["total"]
        print(f"\ntotal: {t['calls']} calls ({t['failed']} failed), tokens {t['tokens_in']}/{t['tokens_out']}, ${t['cost_usd']:.6f}")
        return 0
    if cmd == "pnl":
        p = e.pnl()
        fmt = lambda v: "unknown" if v is None else f"${v:,.2f}"  # noqa: E731
        print("Profit and loss (this run's data folder)")
        for o in p["orders"]:
            print(f"  pilot {o['order_id']} ({o['product_id']}, {o['status']}): {fmt(o['price_usd'])}"
                  + (f" after {o['discount_pct']:g}% off" if o.get("discount_pct") else ""))
        print(f"Revenue booked (not paid):  {fmt(p['revenue_usd'])}")
        print(f"Model cost (Groq):         -${p['model_cost_usd']:.4f}")
        print(f"Delivery cost (harness):    {fmt(p['delivery_cost_usd'])}")
        print(f"Net before delivery cost:   {fmt(p['net_before_delivery_usd'])}")
        for n in p["notes"]:
            print(f"  note: {n}")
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
