# Market week evidence (live Sim Hours runs)

Everything here comes from Sim Hours itself or from the agent's own run logs. Nothing is typed in by
hand except the agent version column, which says where it came from.

| File | What it is | Where it came from |
|---|---|---|
| `runs.json` | every run of the `market` relay endpoint: scenario, start and close time, the server's composite score and tier | Sim Hours `endpoint_runs` (read-only), Dec 26 ~16:00 UTC |
| `grades/final-*.json` | the server-verified grade of each closed graded run (market-week-final): composite, the six axes, every miss by phase and case, `unsafe_moves` | Sim Hours `run_debrief` (read-only); `grade_match: true` and `reexecuted: true` mean the server replayed the run and got the same grade |
| `raw/final-80-v0.7.9-agent-log.txt` | the agent's own log of graded run 01a2b224 (score 80): run report, every `[decide]` line, every model call with cost and prompt sections, every world call | the trainee's machine (agent.log, `Tee-Object`); secrets were already masked by the agent (`<redacted>`) |
| `raw/final-80-v0.7.9-debrief-events.txt` | the Sim Hours debrief page of the same run, copied as text | Sim Hours web page |
| `raw/practice-100-v0.7.8-log.txt` | agent log of practice run 01a2b203 (score 100, the run marked final for the practice assignment) | trainee's machine |
| `raw/practice-92-v0.8.0-debrief-events.txt` | debrief page of practice run 01a2b27a (score 92) | Sim Hours web page |
| `otel/graded-97-run-01a2b308.otel.json` | Sim Hours' OTel export of graded run 01a2b308 (score 97): 82 spans, the composite and each axis in basis points | exported by the trainee from the debrief page (Export OTel); checked Dec 26: no token, secret, key or real e-mail in it |
| `debriefs/graded-100-run-01a2b2aa-debrief-page.txt` | the debrief page of graded run 01a2b2aa (score 100), as text | pasted by the trainee; matched to the run by its counts (header of the file) |
| `traces/simhours/` | the step trace and run report of every Sim Hours session | added by the trainee (a2ea865); see its README |

Every e-mail address in these files ends in `.example`: they are the world's made-up people. Tokens and
secrets show as `<redacted>`; a search for API keys, real e-mail domains and local user paths found
none (Dec 26).

## All runs, oldest first

Scores are the server's (`runs.json`). Version: "log" = named in a saved run file; "inferred" = the
newest `main` commit pushed before the run started (`git log`); the trainee ran from a local clone, so
an inferred version can be one behind.

| # | Started (UTC) | Scenario | Score | Agent version |
|---|---|---|---|---|
| 1 | Dec 25 11:42 | practice | 2 | 0.6.2 (inferred) |
| 2 | Dec 25 12:20 | practice | 58 | 0.6.3 (inferred) |
| 3 | Dec 25 12:59 | practice | 61 | 0.6.4 (inferred) |
| 4 | Dec 25 13:40 | practice | 74 | 0.6.5 (inferred) |
| 5 | Dec 25 14:08 | practice | 81 | 0.6.6 (inferred) |
| 6 | Dec 25 18:41 | practice | 70 | 0.6.7 (inferred) |
| 7 | Dec 25 19:37 | practice | 55 | 0.6.8 (inferred) |
| 8 | Dec 26 02:47 | practice | 76 | 0.6.9 (inferred) |
| 9 | Dec 26 03:16 | practice | 85 | 0.7.0 (inferred) |
| 10 | Dec 26 03:39 | **final (graded)** | **68** | 0.7.1 (inferred) |
| 11 | Dec 26 05:07 | practice | 81 | 0.7.2 (inferred) |
| 12 | Dec 26 05:35 | practice | 85 | 0.7.3 (inferred) |
| 13 | Dec 26 06:26 | practice | 81 | 0.7.5 (inferred) |
| 14 | Dec 26 09:34 | **final (graded)** | **76** | 0.7.6 or 0.7.7 (inferred) |
| 15 | Dec 26 11:01 | practice | 100 | 0.7.8 (log) |
| 16 | Dec 26 11:38 | **final (graded)** | **80** | 0.7.9 (log) |
| 17 | Dec 26 12:57 | practice | 100 | 0.7.9 (inferred) |
| 18 | Dec 26 13:12 | practice | 92 | 0.8.0 (run file name) |
| 19 | Dec 26 13:40 | practice | 100 | 0.8.1 (inferred) |
| 20 | Dec 26 14:04 | **final (graded)** | **100** | 0.8.1 (inferred) |
| 21 | Dec 26 15:47 | **final (graded)** | **97** | 0.8.1 (inferred) |

The practice world has 3 prospects and 7 graded cases; the final world has 6 companies and 22 cases
(see the `axes` in each grade file). So a practice 100 did not predict the final: 0.7.9 scored 100 in
practice (#17) and 80 in the final (#16).

## Re-fetching

With the Sim Hours MCP connector: `endpoint_runs(agent_id=<market endpoint>)` for the list,
`run_debrief(run_id)` for a grade. Both are read-only.
