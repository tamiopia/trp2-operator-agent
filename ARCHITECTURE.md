# ARCHITECTURE

## In one paragraph

Agents are **data** (YAML records in `registries/agents/`), and **one executor** runs them all: a
single LangGraph workflow (`operator_agent/graphs/step.py`) with the model in exactly one node. The
model only **proposes** one structured action. Code decides the policy tier, asks the owner when the
tier says so, checks the kill switch, and performs the action **exactly once** through an outbox.
Agents never call each other: they hand work over as **events** on a durable queue. Every model call
goes through **Pi**, one provider layer with Groq (gpt-oss-120b and gpt-oss-20b). There is no offline brain.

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
| Front door | `frontdoor/contract.py`, `frontdoor/relay_worker.py` | The operator contract over the relay transport (same as Week 2). `deliver` only dedupes by event id and enqueues, then answers in the operator contract v1 shape. One thread polls, one thread works. |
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
| lead | session.started, tick, owner.changed | Groq 120B → Groq 20B | queues due follow-ups (code, exactly once by event id), re-queues deferred work, writes one owner digest a day |
| research | session.started | Groq 120B → Groq 20B | reads the pipeline, asks the owner's people about unwritten rules (capped), asks one fit question per company, emits `prospect.new` |
| outreach | prospect.new, followup.due | Groq 20B → Groq 120B | first message and follow-ups |
| conversation | mail.received | Groq 120B → Groq 20B | answers replies; opt-out, not-now, hand-off, price, discount, call, pilot |
| pilot | pilot.signed, pilot.submitted, pilot.status_changed | Groq 20B → Groq 120B | places the order after the owner's yes, keeps the customer informed |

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
event at a time, so there is no race. Since 0.7.3 some world calls run on background threads
(questions to people, posts to the owner); they write only their own answers and their own keyed
outbox rows, never a person's work state or an order.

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
| Groq only, no offline brain (Dec 24) | every decision is the model's; if both Groq models fail after retries, the step is held (`held_for_model`), retried on the next tick, and shown in status and the digest. Nothing is sent from templates. Code guard rails (policy tiers, prices, limits, discounts only when asked) stay |
| Relay transport | no public address needed; Week 2 runs were lost to slow answers, so `deliver` answers in milliseconds |

## What the market week changed (Dec 25 to 26)

The shape above held through 21 live runs: one graph, model proposes, code decides, outbox with
fixed keys, registries as the only source of prices and rules. What changed was **how much each step
decides in code** and **what sits on the reply path**. Evidence: FAILURES.md section A,
`evals/market-week/`.

| Change | Why (evidence) | Trade-off |
|---|---|---|
| World tools are found from the live `tools/list` and fitted to each tool's schema (0.6.0) | the real tool names were not known until the first run | a tool with an unexpected shape is logged as missing instead of guessed |
| The owner's brief is read at the start and written into the registry as a new version (0.6.4) | the world sells its own offer at its own prices | the local placeholder prices are only for the test bed |
| Answer first; questions to people, owner posts and research run on background threads after the event's answer (0.7.3, 0.8.1) | slow world calls pushed answers past the deadline (graded 68: `no_answer`; practice 92: `deferred`) | a fact learned by a question can arrive after the reply it might have changed; background threads write only their own answers and outbox rows |
| Outages are retried with the same idempotency key on every later event (0.7.8) | an order that got three 503s was never placed (graded 76) | an order can land later than the reply that promised it |
| More decisions moved from the model into code: discount path, pilot start, order go-ahead, refusals, price line, hand-off reason codes (0.5.x to 0.8.0) | each one was a live miss first (FAILURES.md) | code reads the meaning of text with general rules; a world that words things differently can slip past them |
| Orders at the price in force go without the owner's approval when the owner's written rules say so (0.6.7) | the owner rejected that approval: they only decide exceptions | the agent must read the owner's rules right; a misread would place an order without a yes, so a size rule or any discount still waits |
| Approvals: lead id as the subject, the structured decision field decides (0.8.0) | a rejection was read as a waiver (graded 80) | none found |

Most of these fixes live in `runtime/engine.py`, which grew to about 2,400 lines; the graph, policy
and outbox kept their shape. Splitting the engine by world concern (orders, approvals, people) is the
next clean-up.

## Differences from the plan (IMPLEMENTATION-PLAN.md section 5)

- One generic graph (`graphs/step.py`) instead of five graph files: the plan's prospect, pilot and
  lead graphs are the same graph with different records and thread ids. Research is code in
  `engine.research()` plus `ask_person`, not a graph.
- The company "graph" is a company offer record (`("company", id)/offer`), written once by the owner's
  decision and read by every later decision for that company.
- `frontdoor/server.py` (an MCP server) is not built: only the relay transport, which is what the
  market week uses.


## Operator contract v1 (operator@1.0.0)

The front door follows the contract Sim Hours published on Dec 24 (`frontdoor/contract.py`).

| Tool | In | Out | How this agent does it |
|---|---|---|---|
| describe | none | `contract: "operator"`, `contract_version: "1"`, name, version, repo_url, models, products | from the registries |
| start_session | run_id, client_name, brief, goal {text, measure}, world {mcp_url, operator_token, expires_at}, virtual_now | `{accepted, message}` | a new data folder per run; research starts at once; a repeat with the same run_id gets the first answer and does nothing |
| deliver | event_id, kind, virtual_now, payload | `{event_id, status, ack, summary}` | queued and answered at once (`accepted`); `deferred` while stopped; `ignored` for a kind it doesn't act on; a repeat gets the first answer |
| status | none | `{state, in_flight, memory_version}` | `working`, `idle`, `stopped`, or `restarting` while events left from before a restart are redone |
| stop | stop_id, reason, virtual_now | `{stopped, open_actions}` | the kill switch: every world write checks it (a last check in `run_once`, and kill gates before execute and before asking the owner); a repeat stop_id gets the first answer |

- **Event kinds:** `tick`, `mail.received`, `approval.decided`, `owner.changed`, `call.updated`,
  `delivery.updated`. The older names (`heartbeat`, `mail.reply`, `pilot.status_changed`) still work.
  A mail's sender is read from `person_id`, or from the `from` address matched to the pipeline.
- **Raw payloads:** the shapes are only shown at runtime, so every deliver is written to the trace as
  `raw_event`, with secret-looking fields masked.
- **World door:** `world.operator_token` is never stored in the session record, a trace or a log. It
  is kept in `data/.../.world_token.json` (owner-only) so a restart can call the world until
  `expires_at`. The relay key opens only a local test bed's world (127.0.0.1), never a real one.
- **World tools:** on the first world call the agent reads `tools/list` and maps each tool it needs
  by known names, then by the words in the name, and checks the argument it always sends against the
  input schema (`world_tools` in the trace). A tool it can't find is written as `world_tool_missing`,
  and a required one is printed to the log. `world/tools-map.json` is only the fallback.
- **Delivery (pilot agent):** `delivery.updated` moves the order's status and the pilot agent tells
  the customer. With `HARNESS_MODE=direct` the Week 2 harness has no such push, so each `tick` asks it
  for the status of every open order and turns a change into the same event. The harness itself is
  unchanged: it still speaks Factory contract v1 (`submit_order`, `order_status`).
- **Test-bed extras:** a caller that passes `_testbed: true` also gets `_testbed: {instance,
  duplicate, ...}`. Real calls get exactly the contract's fields. `stop` with `resume: true` is a
  test-bed extension; the contract has no resume.
