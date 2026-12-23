"""`python -m operator_agent why <person>`: the timeline of one prospect from the traces, so the owner
(or an interviewer) can see why the agent said what it said: trigger, agent, model, context size,
registry versions, the action, its tier and the rule that decided it."""
from __future__ import annotations

from .trace import Tracer


def why(tracer: Tracer, person: str) -> str:
    allrows = tracer.read()
    threads = {r.get("thread") for r in allrows if (r.get("action") or {}).get("to") == person or str(r.get("thread", "")).endswith(f":{person}")}
    rows = [r for r in allrows if r.get("thread") in threads or r.get("person") == person]
    out = []
    for r in rows:
        node = r.get("node")
        if node == "build_context":
            out.append(f"{r.get('vnow', '')[:16]}  {r.get('agent'):12s} trigger={r.get('trigger')} context~{r.get('context_size')} tok"
                       f" registry={r.get('registry_versions')}{' UNTRUSTED-TEXT-LOOKS-LIKE-INSTRUCTIONS' if r.get('untrusted_flag') else ''}")
        elif node == "propose":
            a = r.get("action") or {}
            out.append(f"{'':18s}proposed {a.get('kind')} ({a.get('intent')}) via {r.get('model')} ${r.get('cost_usd')}"
                       f" claims={a.get('claims')} discount={a.get('discount_pct')}")
        elif node == "policy_check":
            out.append(f"{'':18s}policy -> {r.get('tier')} by {r.get('rule')} {(r.get('detail') or {}).get('why', '')}")
        elif node in ("request_approval", "after_owner", "execute", "defer", "parked"):
            out.append(f"{'':18s}{node}: " + ", ".join(f"{k}={v}" for k, v in r.items()
                                                      if k in ("approval_id", "decision", "result", "until", "event_id")))
    return "\n".join(out) or f"no trace lines for {person}"
