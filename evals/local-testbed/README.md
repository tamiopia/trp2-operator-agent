# Local test bed runs

**These runs used our own local simulator (sim-hours-local), not Sim Hours. They are
development tests, not official results, and no score here is a Sim Hours grade.**

The local test bed is the fake world we run the agent against while developing. It lives
outside this repo (`sim-hours-local`, driven by `node operator.mjs` from
[`../run_evals.py`](../run_evals.py)) and answers the same operator contract, so the agent
cannot tell the difference - but nothing it produces is graded by anyone but us. Numbers from
here belong in a section labelled "Local test bed (not official)" and nowhere else.

## What is in here

`traces/` holds one folder per local session, in the same shape as the Sim Hours traces
(`steps.jsonl` plus `run-report.md`).

**It is empty right now.** Sorting every folder in `data/runs/` on 2026-12-26 by the
`world.mcp_url` recorded in its own `start_session` line found 22 Sim Hours sessions and no
local session: every `data/runs/` folder with a real world URL pointed at
`https://simhours.10academy.org/api/mcp`. Local test-bed work so far was run through
`evals/run_evals.py` (results in [`../results/`](../results/)) and through the offline
sandbox, neither of which writes a `data/runs/<session_id>/` folder.

Local evidence that does exist in the repo:

- [`../results/`](../results/) - eval-runner JSON, one file per agent version. The
  `fake-brain` and `offline` files are local; so is `0.5.5-groq-testbed`.
- [`../../traces/local-crash-restart/`](../../traces/local-crash-restart/) - a local
  crash/restart trace.

Related: [`../market-week/traces/simhours/`](../market-week/traces/simhours/) holds the real
Sim Hours runs and the only official grades.
