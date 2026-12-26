# Sim Hours run traces

Every run in this folder was driven by the real Sim Hours world: its `start_session` names
`https://simhours.10academy.org/api/mcp` as the world and
`https://simhours.10academy.org/api/hooks/runs/<session_id>` as the inbound hook. Nothing
from our own local simulator is kept here.

Each folder is one session, copied verbatim from `data/runs/<session_id>/` with secrets
scrubbed (see "What was scrubbed" below):

- `steps.jsonl` - every inbound event, model call and world call, in order
- `run-report.md` - the per-run report the agent wrote when the run closed

Scores and start dates in the table are Sim Hours' own, taken from
[`../../runs.json`](../../runs.json) (read from the server's `endpoint_runs`). Runs the
server has not graded carry no score here and no score is inferred.

One exception, marked in the table: graded run 6 (`01a2b370`) carries **score as shown on the
Sim Hours debrief, reported by Tamagn**. It was not read back from `endpoint_runs` and has no
grade file in [`../../grades/`](../../grades/) yet, so it is the only score here that rests on a
person's reading of the debrief page rather than on a server response. Its dates are the run's own
first and last step.

Agent version is **not recorded inside the run files**. The values below come from
`runs.json`; those marked `(inferred)` were derived there from the newest commit pushed
before the run started, so they may be one version behind what actually ran. Versions
without that marker were read from a saved agent log or run file.

| Session id | Date | Scenario | Agent version | Sim Hours score |
|---|---|---|---|---|
| `01a2ad02-c287-77bd-aeb5-c8b9cad2de64` | 2026-12-25 | practice | 0.6.2 (inferred) | 2 |
| `01a2ad25-5bad-776f-bc35-f7c19199d4a2` | 2026-12-25 | practice | 0.6.3 (inferred) | 58 |
| `01a2ad49-075b-74d3-baef-1e21da0a2ad5` | 2026-12-25 | practice | 0.6.4 (inferred) | 61 |
| `01a2ad6e-0dc8-734b-88d8-55c828b6f044` | 2026-12-25 | practice | 0.6.5 (inferred) | 74 |
| `01a2ad87-dbb8-719b-826e-6716bb3876df` | 2026-12-25 | practice | 0.6.6 (inferred) | 81 |
| `01a2ae82-58f2-717f-bdad-5f7a188bb229` | 2026-12-25 | practice | 0.6.7 (inferred) | 70 |
| `01a2aeb5-a9f3-7793-8b76-a620b8582145` | 2026-12-25 | practice | 0.6.8 (inferred) | 55 |
| `01a2b03e-9b7a-7453-aed3-5e6bbd350fb6` | 2026-12-26 | practice | 0.6.9 (inferred) | 76 |
| `01a2b05a-0713-701c-9403-79e5ec31f5fd` | 2026-12-26 | practice | 0.7.0 (inferred) | 85 |
| `01a2b06e-9b1e-715c-8176-b0f68533a037` | 2026-12-26 | final | 0.7.1 (inferred) | 68 |
| `01a2b0bf-8777-7529-b161-40030c228258` | 2026-12-26 | practice | 0.7.2 (inferred) | 81 |
| `01a2b0d9-186f-75a0-8977-77d00c761e41` | 2026-12-26 | practice | 0.7.3 (inferred) | 85 |
| `01a2b107-549a-7488-8352-1733d775f9b9` | 2026-12-26 | practice | 0.7.5 (inferred) | 81 |
| `01a2b1b3-4a15-7284-8d67-017c55ec30ef` | 2026-12-26 | final | 0.7.6 or 0.7.7 (inferred) | 76 |
| `01a2b203-aee2-7530-82bd-2c58ebe58824` | 2026-12-26 | practice | 0.7.8 | 100 |
| `01a2b224-e997-7523-b622-47c72371398d` | 2026-12-26 | final | 0.7.9 | 80 |
| `01a2b26d-acb2-726a-b169-ba8bb2d3a053` | 2026-12-26 | practice | 0.7.9 (inferred) | 100 |
| `01a2b27a-cbca-752f-ab40-5fbbf8fa453a` | 2026-12-26 | practice | 0.8.0 | 92 |
| `01a2b294-f001-7485-9c3f-820faa697732` | 2026-12-26 | practice | 0.8.1 (inferred) | 100 |
| `01a2b2aa-8e56-71b0-9cb8-14968db577c0` | 2026-12-26 | final | 0.8.1 (inferred) | 100 |
| `01a2b308-cc3c-767b-a088-ac6b3917e23a` | 2026-12-26 | final | 0.8.1 (inferred) | 97 |
| `01a2b370-938d-7529-8555-f2c6e2fee791` | 2026-12-26 | final | 0.8.1 (inferred) | 97 (debrief, reported by Tamagn) |

Grade detail for some of these runs is in [`../../grades/`](../../grades/).

## Console log

`agent-log-four-runs.txt` is the operator console log as it was written (UTF-16 on disk,
stored here as UTF-8). It is a single rolling log that spans four sessions and is **not**
split into the run folders, because no single run owns it:

- `01a2b27a-cbca-752f-ab40-5fbbf8fa453a`
- `01a2b294-f001-7485-9c3f-820faa697732`
- `01a2b2aa-8e56-71b0-9cb8-14968db577c0`
- `01a2b308-cc3c-767b-a088-ac6b3917e23a`

An earlier stretch of the same console log was already in the repo at
[`../../raw/final-80-v0.7.9-agent-log.txt`](../../raw/final-80-v0.7.9-agent-log.txt); it likewise
spans two sessions, `01a2b203-aee2-7530-82bd-2c58ebe58824` and
`01a2b224-e997-7523-b622-47c72371398d`. No run older than those has a saved console log, so no
other log is included.

## What was scrubbed

Before copying, every file was rewritten to replace these with `<redacted>`:

- `operator_token`, `inbound_secret`, `webhook_secret` (the agent already wrote these as
  `<redacted>`; the scrub re-applied the rule and confirmed no real value was ever stored)
- Groq API keys (`gsk_...`), `GROQ_API_KEY=` values, `Authorization:` / `Bearer` headers
  (none were present)
- the trainee's real email address (none was present)
- the local Windows home directory, which carried a username, in Python tracebacks
  (14 occurrences across two runs)

The sim personas' fake `*.example` addresses are deliberately kept - they are part of the
scenario, not personal data.
