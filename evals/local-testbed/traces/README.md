# Local test bed traces

**These runs used our own local simulator (sim-hours-local), not Sim Hours. They are
development tests, not official results, and no score here is a Sim Hours grade.**

One folder per local session, each holding `steps.jsonl` and `run-report.md`.

**No runs yet.** On 2026-12-26 every `data/runs/<session_id>/` folder with a real world URL
named `https://simhours.10academy.org/api/mcp` in its `start_session` line, so all of them
went to [`../../market-week/traces/simhours/`](../../market-week/traces/simhours/). Local
test-bed work to date ran through `evals/run_evals.py`, which does not write a per-session
run folder.

| Session id | Date | Agent version |
|---|---|---|
| _(none)_ | | |

No score column: the local simulator does not grade, and a Sim Hours grade can never come
from here. See [`../README.md`](../README.md).
