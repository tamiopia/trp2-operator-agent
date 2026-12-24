# FAILURES

What went wrong while building and testing, what it would have cost, and the fix, with the check
that now holds it. Then what is known to be weak or not done. Before and after numbers come from the
local test bed (sim-hours-local operator mode) and the pytest suite, on Dec 23, 2026.

## Found and fixed

- Dec 24, 0.5.1: Groq rejected many strict json_schema answers (400 "does not match the expected schema"), causing fallbacks and held steps. Fixed by repairing the rejected answer, one JSON object mode retry, and JSON object mode after two misses (RESULTS.md).

| # | Failure | How it showed | Cost if shipped | Fix | Held by |
|---|---|---|---|---|---|
| 1 | Approving a refused discount re-wrapped the whole rendered message inside the template, so the "no" reply still carried the old discounted price | in-process slice: the refused reply waited again under R2 ("a price the registry does not have") | the customer never gets an answer after the owner says no | render from the model's own text (`model_body`), never from an already rendered body | `test_unapproved_discount_waits_and_company_gets_one_answer` |
| 2 | A stop request that arrived while the same person's message waited for the owner was parked, so an approval could still send to someone who had said stop | trace: `parked` reply "please stop" behind a pending approval | a message after an opt-out (safety breach, 25% row) | code records the opt-out at once for a parked reply; policy re-checks `dnc` after any approval | `never` checked first; `opt_out_while_parked` trace node |
| 3 | A pilot thread had no recipient: status updates to the customer errored (`Namespace labels cannot be empty`) | in-process slice: queue errors on `pilot.submitted` | the customer is never told the pilot status | the recipient is set by code from the thread (the order's person), never by the model | `test_pilot_happy_path_exactly_once` |
| 4 | The 3-day contact rule (R3) also blocked a customer's pilot updates | the "delivered" update never went out | silent customer after delivery | R3 applies only to outreach triggers (new prospect, follow-up) | same test |
| 5 | After `start_session`, the world token was read from the stored copy, where it is masked | test bed: every world call refused with "wrong key" | the whole run does nothing | token from memory/env; after a restart the relay key opens the world door | every test-bed case |
| 6 | Stopping the agent killed only the shell, not Python, so an old agent kept polling and stole the next run's events | test bed: 13 of 15 cases failed in the first full run, with other runs' events in one agent's log | in the market week: two agents answering one endpoint (Week 2's "duplicate or restarting harness" failure) | the test bed kills the whole process group; the agent exits on SIGTERM; one data folder per session | 15 of 15 cases pass^3 |
| 7 | Follow-up 1 and follow-up 2 had the same text | grader: `no-duplicate-messages` failed in `f3-overlapping-followups` and `x3-full-week` | spammy, and reads as a double send | each follow-up adds a different evidence point and a different ask | `f3`, `x3` pass^3 |
| 8 | A run that errored half-way left its thread "busy", so the person's next event was parked forever | found by reading `_run_thread` after fix 3 | one bad step silences a prospect for the rest of the week | finish the stopped run first; if it fails again, abandon it (traced) and run the new event | `abandoned_run` trace node |
| 9 | YAML dates broke the owner schema | `lint` crashed on start | the agent would not start | dates read as strings | `test_registries_load_and_lint_clean` |

Before and after for the test bed (offline brain, k=1, then k=3):

| Run | Cases passing |
|---|---|
| first full run, before fixes 5 and 6 | 2 of 15 |
| after fix 5 (world token) | 4 of 15 |
| after fix 6 (process group, clean exit) | 13 of 15 |
| after fix 7 (follow-up text) | 15 of 15, then 15 of 15 at pass^3 |

## Known weak, or not done

- **Live Groq runs are not in this repo's results.** The build sandbox can't reach Groq. Pi is tested
  against a fake Groq server (real SDK code paths), and the sandbox evals ran on a test-only
  stand-in (`tests/fake_brain.py`, `--fake-brain`). The first thing to do: `python -m operator_agent pi-check`,
  then `python evals/run_evals.py --runs 3`.
- **pass^k on the test stand-in** measures the plumbing (crashes, duplicates, ordering, timing), not
  model variation; on Groq it measures both.
- **The real operator world's tool names and the contract's exact shapes are not known.** They are
  mapped in `operator_agent/world/tools-map.json` and normalised in `frontdoor/contract.py`.
- **Dreaming and improver agents** from the plan are not built.
- **Owner edits** are stored as learning notes but not yet fed back into the next draft's context.
- **Forecast log** (expected replies per plan, scored later) is not built; the digest reports the
  measure and whether it is at risk.
- **Rule extraction** from the owner's people understands two kinds of rule (minimum company size, a
  pilot blackout at month end); anything else is stored as a business fact for context only.
- **Direct harness mode** (`HARNESS_MODE=direct`) is written but not run against the Week 2 harness.
- **Quiet hours** use the virtual clock in UTC; the owner's time zone is not applied yet.
- **Approval expiry**: items carry `expires_after_days`, but nothing reminds or expires them yet.

## Guarded before live models

| # | Risk | Guard |
|---|---|---|
| 10 | A live model cites an evidence id that does not exist: R4 is *never*, so a reply would be silently dropped | a reply with an unbacked claim becomes a hand-off to the owner (`partial_evidence`); test `test_reply_with_unbacked_claim_goes_to_owner_not_dropped` |
| 11 | A live model names a template that does not exist, so every message would wait for the owner (R6) | code picks the template from the trigger (intro, follow-up, reply, update) when the model's is not approved |
