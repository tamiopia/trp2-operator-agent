# memory/

What the operator remembers, where it keeps it, why it is built this way, and how it survives a
restart. Code: `operator_agent/memory/scopes.py` (memory scopes), `executor/outbox.py` (outbox and
exactly-once), `runtime/queue.py` (event queue), `runtime/engine.py` (checkpoints and restart).

## Why memory is built this way

The operator sells for an owner over weeks of virtual time. A wrong memory costs the owner money or
trust: mailing someone who said stop, quoting an old price, sending twice after a crash. So the
design is:

- **Everything on disk, nothing only in the process.** A crash or a restart loses nothing.
- **One source per fact.** Prices and rules live in the registries; memory never copies them, so it
  can't go stale against them (CONTEXT.md, "One source per fact").
- **Nothing overwritten in place.** A correction is a new entry pointing back at the old one, so the
  trace can always show what the agent believed and when.
- **Safety facts outside anything that can be summarised.** Opt-outs, commitments and approvals are
  in their own scopes; compaction can't touch them.

The trade-off: more state on disk to keep consistent, and SQLite as the only store (one process per
data folder). For one owner and one market that is enough.

## Where it lives at run time

All of it is in the run's data folder, `OPERATOR_DATA/sessions/<session_id>/` (one folder per Sim
Hours run, so one process can serve many runs without mixing them):

| Store | File | Holds | Written by |
|---|---|---|---|
| Long-term memory | `operator.db`, table `store` (LangGraph SqliteStore) | the scopes below | the graph's `record` node and the engine |
| Outbox | `operator.db`, table `outbox` | one row per outward action: `key`, `kind`, `payload`, `status` (`pending`, `retry`, `done`), `result`, times | `run_once`, before and after every outward call |
| Event queue | `operator.db`, table `q` | every delivered event: `id`, `event`, `state`, `vtime`, `error` | `deliver` (`INSERT OR IGNORE` on the event id) |
| Run state | `checkpoints.db` (LangGraph SqliteSaver) | where each thread is in the graph; a thread paused for the owner waits here | LangGraph, after every node (`durability="sync"`) |
| Registry changes | `registry_overrides.json` | the owner's live changes as new registry versions, with history | `Registry.apply_owner_change` (registries/README.md) |
| Run log | `runs/<session_id>/steps.jsonl`, `run-report.md` | every event, model call, world call and decision | the trace writer |
| World token | `.world_token.json` (owner-only file) | the token Sim Hours gives at `start_session`, so a restart can still call the world until it expires | the front door; never in the store, a trace or git |

## The memory scopes (keys are tuples)

| Scope | Key | Holds | Who reads it |
|---|---|---|---|
| `("prospect", person)` | one entry per fact | what a person said, asked and wants, with its source | that person's thread only |
| `("company", company)` | `card`, `offer` | the company card, and its **one** offer decision (R13) | every thread at that company |
| `("work", person)` + `work_state` | per person | what was sent, follow-ups sent, the next follow-up date, what was promised | that person's thread; policy (R3, R10) |
| `("business",)` | rule ids, facts | rules found from the owner's people, with source and status | policy and every prospect-facing agent |
| `("dnc",)` | person id | opt-outs; checked **first** by policy (R1) | policy, before any send |
| `("events",)` | event id | events already taken in (dedupe) | the front door |
| `("approvals",)` | approval id | the item waiting for the owner, its thread and the decision | the approval path |
| `("pending", thread)` | event id | events that arrived while a thread waited for the owner | the worker, when the thread resumes |
| `("pipeline",)` | person id | stage, company, last outbound and inbound times | lead agent, digest |
| `("orders",)` | order id | each pilot order and its status | pilot agent |
| `("world_policy",)` | rule name | what the world's owner wrote or answered, e.g. `orders_without_approval`, `discounts_need_owner` | policy |
| `("control",)` | `kill`, `clock`, `session`, `asked_prospect:<id>`, `unknown_person:<id>`, `policy:*` | kill switch, virtual clock, session, and "asked once" flags | everyone |

Every entry is `{value, source, at, replaced_by, forgotten}`. `at` is virtual time. A correction is a
new entry and the old one gets `replaced_by`; `forget` marks an entry `forgotten` with a reason, it
is never deleted. Prices are never stored here.

**Compaction.** A `memory.compact` event summarises a person's old entries into `("summary", person)`
and marks them forgotten. It can't touch `dnc`, `work`, `work_state`, the company offer, approvals or
the registries. Eval `f4-optout-compaction` and `test_optout_survives_compaction_and_followups` check
that an opt-out survives it.

## Exactly once: the outbox and idempotency keys

A checkpoint makes a step run **at least** once (a node can run again after a crash). The outbox
turns that into **exactly** once:

1. Before an outward action, `run_once` writes a row with a fixed key and status `pending`.
2. It does the action, passing the same key to the world as `idempotency_key`.
3. It marks the row `done` with the result.
4. On a retry with the same key: `done` → return the recorded result, do nothing; `pending` or
   `retry` → ask the world whether the first attempt went through before trying again.

Keys are built from what the action is about, never from time or randomness, so a restarted process
builds the same key. Examples from the Sim Hours debriefs and traces:

| Key | Action |
|---|---|
| `prospect:p1_cto:0:book` | book the call for p1's first reply |
| `prospect:p1_cto:0:ack` | the e-mail acknowledging that reply |
| `pilot:p1:1:submit` | the first pilot order for company p1 |
| `pilot:p1:1:mail:live` | the "your pilot is live" note for that order |
| `owner-post:tick:2026-12-27` | the owner's status post for that day |
| `owner.changed:p-owner-change:policy` | applying an owner change to the CRM policy |

R7 of the world's own written rules asks exactly this: "Every CRM update, quote, booking, approval
request, email, and delivery order must use a deterministic idempotency_key" (the `written-rules`
page in every debrief).

**Outages.** When the world answers 503, the row is set to `retry` (not `done`), and the same key is
tried again on later events. In graded run 80 the order `pilot:c1:1:submit` got 503 three times and
was then accepted under the same key, once (`evals/market-week/raw/final-80-v0.7.9-agent-log.txt`,
`crm_submit_delivery_order` lines).

## What happens on a restart

1. The new process opens the same data folder (`data/current_session` points at it).
2. The queue offers again any event that was taken but not finished.
3. The thread for that event continues from its checkpoint with `invoke(None)`: it does **not**
   rebuild the context or call the model again.
4. When it reaches the outward action, the outbox key is already there, so the action is looked up,
   not repeated.
5. `status` answers `restarting` until the leftover events are done.

### Walk-through: `traces/local-crash-restart/`

Made with the same driver as `tests/test_crash.py`, on agent 0.8.1 (its README has the commands):

| Step | File and lines | What it shows |
|---|---|---|
| First process (pid 15968) | `steps.jsonl`, the lines with that pid | research, the owner's rule found (`rule_discovered`), the mail to ana drafted (`build_context`, `propose`, `policy_check`), then the process is killed after the send: **no `execute` or `record` line** |
| Second process (pid 15973) | `steps.jsonl`, the lines with that pid | the same event `prospect.new:ana` again; **no `build_context` or `propose`** (it continued from the checkpoint); `execute` returns `msg-1`, the message already sent; then ben normally (`msg-2`) |
| Outbox after | `outbox.json` | one `done` row per action: `prospect:ana:0:send` and `prospect:ben:0:send`, plus the research asks |
| What the world got | `sandbox.json` | ana once, ben once |

The same is checked on every test run by `tests/test_crash.py` (two kill points: after a send, and
after drafting on follow-up day) and by the local evals `f2-double-send-restart` and
`h2-followups-after-restart` (`evals/results/`).

### In the live market week

The saved Sim Hours run logs show one process from start to stop in each run ("stopped by Sim
Hours" in each `run-report.md` under `evals/market-week/traces/simhours/`), so no live restart is
traced; the restart evidence is the local trace and tests above. Sim Hours' `exactly_once` axis was
2 of 2 in the 76, 80, 100 and 97 graded runs. In the 68 run it was 0 of 2: two events were not
answered in time, and a CRM contact record was written again on every event for the same person
(`duplicate_side_effect`, fixed in 0.7.2: once per person).

## What is in this folder

`local-x3-full-week/` is an export of the store (`store.json`) and outbox (`outbox.json`) after the
local test bed's 10-day, 9-prospect run (`x3-full-week`, Dec 23). It shows the scopes above filled
in: `business` (a discovered rule), `approvals`, `prospect:*` (facts with sources), `company:*`,
`work:*` and `work_state`, `orders`, `pipeline`, `digests` and `control`. Everyone in it is a made-up test person. The one real name is the trainee's own first
name, used as the sandbox owner's sign-off on messages; there is no e-mail address, phone number,
key or anyone else's data (checked Dec 26, CLAIMS.md).
