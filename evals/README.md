# evals/

Three layers of checks, from cheapest to most real. RESULTS.md has the numbers; FAILURES.md has what
each layer caught.

| Layer | What | Where | Latest result |
|---|---|---|---|
| Unit and flow tests | registries, policy tiers, outbox, crash and restart, contract shapes, every market-week fix against a fake market world with the live tool names | `tests/` (`pytest -q`) | 129 passed on 0.8.1 (Dec 26) |
| Local test bed | 15 held-out cases (6 failure, 6 happy twins, 3 extra) in sim-hours-local operator mode; the grader and cases live outside this repo so the agent can't see the checks; pass^k | `run_evals.py`, results in `results/` | 15 of 15 pass^3 on live Groq (0.5.5, `results/0.5.5-groq-testbed-2026-12-24.json`); 15 of 15 on the test stand-in up to 0.8.0 (`results/0.8.0-fake-brain-2026-12-26.json`) |
| Sim Hours market week | the real practice (7 cases) and graded (22 cases) worlds, live Groq | `market-week/` | best graded run 100 (`market-week/grades/final-100-01a2b2aa.json`) |

Files in `results/` named `fake-brain` used a test-only stand-in for the model: they test the plumbing
(crashes, duplicates, ordering, timing), not the model. `groq` and `market-week` results used the live
models.

How the layers fed each other: a live miss in Sim Hours became a test in `tests/` (against
`tests/market_world.py`), then the local test bed was re-run to check nothing else broke, then the
next practice run. The local test bed did not predict the market world well (15 of 15 locally, 2 on
the first practice run), because the real world's tool names, envelopes and owner behaviour were
unknown until then.

Run them:

```
python -m pytest -q
python evals/run_evals.py --sim ../sim-hours-local --runs 3      # needs GROQ_API_KEY
```
