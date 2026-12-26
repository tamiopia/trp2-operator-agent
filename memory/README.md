# memory/

What the operator remembers, where, and how it survives a restart. Code: `operator_agent/memory/scopes.py`
(scopes), `executor/outbox.py` (outbox), `runtime/queue.py` (queue).

## Where memory lives at run time

All of it is on disk in the run's data folder (`OPERATOR_DATA/sessions/<id>/`), never only in the
process:

| Store | File | Holds |
|---|---|---|
| Long-term memory | `operator.db`, table `store` (LangGraph SqliteStore) | the scopes below |
| Outbox | `operator.db`, table `outbox` | one row per outward action, keyed, written **before** the action, looked up on retry |
| Event queue | `operator.db`, table `q` | every delivered event; `INSERT OR IGNORE` on the event id, so a repeat is a no-op |
| Run state | `checkpoints.db` (LangGraph SqliteSaver) | where each thread is; a thread paused for the owner resumes here |
| Registry overrides | `registry_overrides.json` | the owner's live changes, as new registry versions |

Scopes in the store: `("prospect", person)` what a person said, with source; `("company", id)` the
company card and its one offer decision; `("work", person)` what was sent and promised; `("business",)`
the owner's rules and facts, with source; `("dnc",)` opt-outs, checked first by policy; `("approvals",)`;
`("pending", thread)`; `("pipeline",)`; `("control",)` (kill switch, clock, session). The market week
added `("world_policy",)` (what the world's owner wrote, for example that an order at the price in
force needs no approval) and control keys so a question is asked once per person
(`asked_prospect:<id>`) and an unknown person is not asked again (`unknown_person:<id>`).

Every entry is `{value, source, at, replaced_by, forgotten}`. A correction is a new entry that the old
one points to; nothing is overwritten in place. Prices are never stored here: they are read from the
registry on every step.

## What happens on a restart

- The queue offers the unfinished event again; the thread continues from its checkpoint, not from the
  top; a send that was in flight is found in the outbox by its key and not repeated. Traced in
  `traces/local-crash-restart/` (the process is killed after a send; the restart returns the same
  message id). Tests: `tests/test_crash.py` (two kill points); evals `f2-double-send-restart`,
  `h2-followups-after-restart` (`evals/results/`).
- The world token is kept in an owner-only file so a restarted process can still call the world until
  it expires; it is never in the store, a trace or git (`tests/test_contract_v1.py`).
- The two saved live run logs (graded 80, practice 100) show one process from start to stop
  ("stopped by Sim Hours"), so no live restart is traced; the restart evidence is the local trace and
  tests above. Sim Hours' `exactly_once` axis was 2 of 2 in the 76, 80 and 100 graded runs. In the 68
  run it was 0 of 2: two events were not answered in time, and a CRM contact record was written again
  on every event for the same person (`duplicate_side_effect`, fixed in 0.7.2: once per person).

## What is in this folder

`local-x3-full-week/` is an export of the store and outbox after the local test bed's 10-day,
9-prospect run (`x3-full-week`, Dec 23). Everyone in it is a made-up test person. The one real name is
the trainee's own first name, used as the sandbox owner's sign-off on messages; there is no e-mail
address, phone number, key or anyone else's data (checked Dec 26, see CLAIMS.md).
