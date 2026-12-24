# ARCHITECTURE

## In one paragraph

Agents are **data** (YAML records in `registries/agents/`), and **one executor** runs them all: a
single LangGraph workflow (`operator_agent/graphs/step.py`) with the model in exactly one node. The
model only **proposes** one structured action. Code decides the policy tier, asks the owner when the
tier says so, checks the kill switch, and performs the action **exactly once** through an outbox.
Agents never call each other: they hand work over as **events** on a durable queue. Every model call
goes through **Pi**, one provider layer with Groq (gpt-oss-120b and gpt-oss-20b) and an offline rule brain behind it.

```
 Sim Hours / local test bed                    this agent
 ┌──────────────────────┐   relay (agent polls)   ┌───────────────────────────────────────────────┐
 │ operator contract:   │ ───────────────────────▶│ front door (frontdoor/)                       │
 │ describe, start_     │◀─────────────────────── │  describe · start_session · deliver · status  │
 │ session, deliver,    │   answers in ms         │  · stop        deliver = dedupe + enqueue only│
 │ status, stop         │                         └───────────────┬───────────────────────────────┘
 │                      │                                         │ queue (SQLite)
 │ world MCP door:      │                         ┌───────────────▼───────────────────────────────┐
 │ mail, pipeline,      │◀── every outward call ──│ worker: router → thread id → ONE graph        │
 │ calendar, approvals, │   carries a fixed key   │  build_context → propose (Pi) → policy_check  │
 │ ask_person, delivery │                         │   ├ act/tell → kill_gate → execute → record   │
 └──────────────────────┘                         │   ├ wait → request_approval → await_owner     │
        ▲                                         │   │        (interrupt) → after_owner → policy │
        │ Factory contract v1                     │   ├ defer → record      └ never → record      │
 ┌──────┴───────────────┐                         └───────┬─────────────┬─────────────┬───────────┘
 │ Week 2 delivery      │◀── pilot agent only ────  outbox + store    checkpoints     traces
 │ harness (unchanged)  │    world/harness.py       data/operator.db  data/          data/traces/
 └──────────────────────┘                                             checkpoints.db  steps.jsonl
```

## The pieces, and where they live

| Piece | File | What it does |
|---|---|---|
| Registries | `registries/`, `operator_agent/registry/` | owner (goal, rules, templates, voice), products (offer, evidence, limits, delivery channel), agents (role, model, tools with tiers, context recipe, triggers). Pydantic schemas (`registries/schemas/`); an entry that fails is skipped and reported, never read. Inheritance: `outreach` and `conversation` extend `base-prospect-facing`. |
| Front door | `frontdoor/contract.py`, `frontdoor/relay_worker.py` | The operator contract over the relay transport (same as Week 2). `deliver` only dedupes by event id and enqueues, then answers. One thread polls, one thread works. |
| Router | `runtime/engine.py: handle()` | event → thread id: `prospect:<person>`, `pilot:<company>:<n>`, `lead:<session>`. Approvals resume the thread they belong to. |
| The one graph | `graphs/step.py` | build_context → propose → policy_check → wait / act / tell / defer / never. `durability="sync"`, every side effect in its own node with a fixed key, `interrupt()` alone in its node. |
| Pi (models) | `pi/` | `provider:model` ids, static primary + fallback chain per agent, retries with exponential backoff and jitter, cost per call per agent, a daily cost guard. |
| Policy | `executor/policy.py` | tiers from the registries only (see RULES.md). |
| Outbox | `executor/outbox.py` | a row per outward action, written before the action, looked up on retry. |
| Context | `context/recipes.py`, `context/render.py`, `context/untrusted.py`, `context/compaction.py` | see CONTEXT.md. |
| World | `world/mcp.py`, `world/sandbox.py`, `world/tools-map.json` | one interface; the MCP adapter maps logical tool names to the world's names. |
| Harness adapter | `world/harness.py` | submit / status / result to the Week 2 harness (Factory v1), via the world's delivery service or directly. |
| Observability | `observability/trace.py`, `why.py` | one JSONL line per step; `python -m operator_agent why <person>`. |

## The agents

| Agent | Wakes on | Model (primary → fallback) | Does |
|---|---|---|---|
| lead | session.started, heartbeat, owner.changed | Groq 120B → Groq 20B → offline | queues due follow-ups (code, exactly once by event id), re-queues deferred work, writes one owner digest a day |
| research | session.started | Groq 120B → Groq 20B → offline | reads the pipeline, asks the owner's people about unwritten rules (capped), asks one fit question per company, emits `prospect.new` |
| outreach | prospect.new, followup.due | Groq 20B → Groq 120B → offline | first message and follow-ups |
| conversation | mail.reply | Groq 120B → Groq 20B → offline | answers replies; opt-out, not-now, hand-off, price, discount, call, pilot |
| pilot | pilot.signed, pilot.submitted, pilot.status_changed | Groq 20B → Groq 120B → offline | places the order after the owner's yes, keeps the customer informed |

The research and lead steps that must be exact (follow-up timing, rule extraction, fit by company
size) are code; the model writes text and picks the action. Dreaming and improver agents from the
plan are **not built** (see FAILURES.md, "not done").

## How one event travels

1. Sim Hours calls `deliver({event_id, type, virtual_now, payload})`. The front door writes it to the
   queue (`INSERT OR IGNORE` on the event id: a second delivery is a no-op) and answers at once.
2. The worker takes it, sets the virtual clock, and routes it to a thread id.
3. The thread's checkpoint decides:
   - same event, run unfinished (we crashed) → continue with `invoke(None)`, never from the top;
   - thread paused for the owner or the kill switch → park the event in `("pending", thread)`;
     a stop request is recorded at once even then;
   - otherwise → run the graph with the event.
4. When a paused thread finishes, its parked events are replayed in order.

## Hand-offs between agents

Agents never call each other. `conversation` proposes `signal_pilot` → the executor writes the
order record and enqueues `pilot.signed` → the pilot thread picks it up. `research` enqueues
`prospect.new`; `lead` enqueues `followup.due`. Every hand-off is an event with a deterministic id,
so it is traced and deduped like any other event.

## One writer per thing

A prospect thread is the only writer of that person's file and work state; a pilot thread is the
only writer of its order; the company offer is written only after the owner decides (in
`after_owner`). LangGraph runs one thread at a time per thread id, and the single worker runs one
event at a time, so there is no race.

## Storage (decision 5 of the Dec 23 call)

- `data/operator.db`: the LangGraph `SqliteStore` (long-term memory scopes), the outbox, the event
  queue, the kill switch, the model-call log.
- `data/checkpoints.db`: the LangGraph `SqliteSaver` (run state only).
- `data/traces/steps.jsonl`, `data/registry_overrides.json` (the owner's live changes).
- Each session gets its own folder under `data/sessions/<id>/`, so one process can serve many
  practice runs; `data/current_session` lets a restart find it.

## Decisions and why

| Decision | Why |
|---|---|
| LangGraph as a custom workflow, not a supervisor | the cohort recommended LangGraph; `langgraph-supervisor` is no longer maintained; letting the model pick routes makes policy and exactly-once hard to test, and those are graded |
| One graph for all agents | agents are data (instructor: "any agent is a schema an execution engine runs"); a new specialist is a YAML file and a trigger |
| Model proposes, code disposes | rules in a prompt hold 38 to 53% of the time (AdhereBench, from the tutorial); rules in code hold every time |
| Prices rendered by code from the registry | a model can't write a stale or invented price; every message records the registry version |
| Outbox + fixed key for every send | a checkpoint gives at-least-once; the key makes a repeat harmless (decision 4) |
| Pi with a static model per agent and a fallback chain | decision 1 and 2 of the call; dynamic routing later |
| Offline rule brain as the last fallback | tests and evals run free and repeatably; if every live model fails, the run still does something safe (a reply is handed to the owner, never dropped) |
| Relay transport | no public address needed; Week 2 runs were lost to slow answers, so `deliver` answers in milliseconds |

## Differences from the plan (IMPLEMENTATION-PLAN.md section 5)

- One generic graph (`graphs/step.py`) instead of five graph files: the plan's prospect, pilot and
  lead graphs are the same graph with different records and thread ids. Research is code in
  `engine.research()` plus `ask_person`, not a graph.
- The company "graph" is a company offer record (`("company", id)/offer`), written once by the owner's
  decision and read by every later decision for that company.
- `frontdoor/server.py` (an MCP server) is not built: only the relay transport, which is what the
  market week uses.
