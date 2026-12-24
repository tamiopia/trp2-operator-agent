"""run-report.md for one Sim Hours run, from runs/<session_id>/steps.jsonl.

Per workflow (one prospect's outreach and conversation, one pilot, the lead's digests): the last step it
reached, every failure, hold or code correction on the way, and one "what to fix" line. Everything here
is read from the trace; nothing is estimated."""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict

# node -> (severity, what it means, what to fix)
PROBLEMS = {
    "model_unavailable": ("FAIL", "both Groq models failed; the step was held for the next tick",
                          "check GROQ_API_KEY, Groq rate limits and the error below; run `python -m operator_agent pi-check`"),
    "error": ("FAIL", "the step raised an error", "read the error below; it is a bug in the agent"),
    "unrouted": ("FAIL", "an event reached no workflow", "the event kind or its ids are not handled: add it to engine.handle"),
    "harness_status_error": ("FAIL", "the delivery harness could not be asked for a status", "check the harness URL and that it is running"),
    "world_token_expired": ("FAIL", "the world token expired", "Sim Hours must start a new session"),
    "world_token_missing": ("FAIL", "no world token", "start_session did not carry world.operator_token"),
    "model_fallback": ("WARN", "the first model failed and the second answered", "if this repeats, look at the first model's error"),
    "model_answer_repaired": ("WARN", "Groq rejected the model's JSON and code repaired it", "the prompt or schema is hard for this model"),
    "handoff_reason_fixed": ("WARN", "the model gave a reason code that is not the owner's", "the agent's instructions should list the codes"),
    "pilot_path_from_handoff": ("WARN", "the model did not take the pilot path; code did", "the conversation/pilot instructions are not followed by this model"),
    "price_from_registry": ("WARN", "the model wrote a price or left it out; code put the registry price in", "the 'never write prices' rule is not followed by this model"),
}


def _wf(thread: str, agent: str) -> str:
    if not thread:
        return f"other ({agent or 'engine'})"
    kind, _, who = thread.partition(":")
    return {"prospect": f"prospect {who}", "pilot": f"pilot {who}", "lead": "lead (digest)"}.get(kind, thread)


def build(steps: list[dict], sid: str) -> str:
    flows: dict[str, list[dict]] = defaultdict(list)
    for t in steps:
        flows[_wf(t.get("thread") or "", t.get("agent") or "")].append(t)
    events = Counter(t.get("kind") for t in steps if t.get("node") == "raw_event")
    props = [t for t in steps if t.get("node") == "propose"]
    cost = sum(float(t.get("cost_usd") or 0) for t in props)
    wc = [t for t in steps if t.get("node") == "world_call"]
    wbad = [t for t in wc if not t.get("ok")]
    stopped = any(t.get("node") == "stop" for t in steps)
    out = [f"# Run report: {sid}", "",
           f"Inbound events {sum(events.values())} ({', '.join(f'{k} {n}' for k, n in events.most_common()) or 'none'}); "
           f"model steps {len(props)} (${cost:.4f}); world calls {len(wc)}, failed {len(wbad)}; "
           f"{'stopped by Sim Hours' if stopped else 'not stopped yet'}.", ""]
    fails = warns = 0
    out += ["| Workflow | Last step reached | Problems | What to fix |", "|---|---|---|---|"]
    detail: list[str] = []
    for name, ts in sorted(flows.items(), key=lambda kv: (kv[0].startswith("other"), kv[0])):
        if name.startswith("other") and not any(t.get("node") in PROBLEMS for t in ts):
            continue
        acts = [t for t in ts if t.get("node") in ("execute", "request_approval", "after_owner", "defer", "parked")]
        last = acts[-1] if acts else (ts[-1] if ts else {})
        a = last.get("action") or {}
        kind = last.get("kind") or a.get("kind") or ""
        reached = f"{(last.get('vnow') or '')[5:16]} {last.get('node')} {kind}".strip()
        if last.get("node") == "request_approval" and not any(t.get("node") == "after_owner" for t in ts[ts.index(last):]):
            reached += " (still waiting for the owner)"
        probs = [(t, PROBLEMS[t["node"]]) for t in ts if t.get("node") in PROBLEMS]
        probs += [(t, ("FAIL", f"world call {t.get('tool')} failed", "read the error; check the world tool's name and args"))
                  for t in ts if t.get("node") == "world_call" and not t.get("ok")]
        nf = sum(1 for _, p in probs if p[0] == "FAIL"); nw = len(probs) - nf
        fails += nf; warns += nw
        fix = next((p[2] for _, p in probs if p[0] == "FAIL"), next((p[2] for _, p in probs), "nothing"))
        out.append(f"| {name} | {reached} | {nf} fail, {nw} warn | {fix} |")
        for t, (sev, what, _) in probs:
            why = t.get("why") or t.get("error") or t.get("model_reason") or t.get("fixes") or t.get("to_model") or ""
            detail.append(f"- {sev} {(t.get('vnow') or '')[5:16]} {name} ({t.get('agent') or ''}): {what}. {str(why)[:200]}")
    out += ["", f"{fails} failure(s), {warns} warning(s).", ""]
    if detail:
        out += ["## Failures and corrections, in order", ""] + detail + [""]
    out += ["Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as",
            "propose with prompt, answer and repairs, world calls as world_call with args and result).", ""]
    return "\n".join(out)


def write_report(run_dir, sid: str) -> str:
    path = os.path.join(str(run_dir), "steps.jsonl")
    steps = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                steps.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    md = build(steps, sid)
    with open(os.path.join(str(run_dir), "run-report.md"), "w", encoding="utf-8") as f:
        f.write(md)
    return md
