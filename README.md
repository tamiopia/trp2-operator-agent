# TRP2 Week 3: the operator agent

An operator that sells the owner's products (first among them the Week 2 verified delivery harness)
to small software teams: it finds and writes to prospects, answers replies, books calls, places
pilots through the harness, and reports to the owner, under the owner's rules, exactly once, across
crashes and restarts.

- **Framework:** LangGraph 1.3 as a custom workflow (one graph, the model in one node).
- **Agents:** lead, research, outreach, conversation, pilot. Each one is a YAML record in
  `registries/agents/`, run by one executor.
- **Models:** through **Pi**, one provider layer, all on **Groq** (one key, `GROQ_API_KEY`):
  `openai/gpt-oss-120b` for lead, conversation and research, `openai/gpt-oss-20b` for outreach and
  pilot. Each agent falls back to the other Groq model. There is no offline brain: when both fail,
  the step is held and retried on the next tick, and nothing is sent from templates.
- **Storage:** SQLite. `data/operator.db` (long-term memory, outbox, queue) and `data/checkpoints.db`
  (LangGraph checkpoints).
- **Contract:** operator contract v1, operator@1.0.0 (`describe`, `start_session`, `deliver`, `status`, `stop`) over
  the Sim Hours relay.
- **Test bed:** [sim-hours-local](https://github.com/tamiopia/sim-hours-local), operator mode (branch
  `claude/project-thread-aqg5fg`): 15 cases, a grader on the market-week rubric rows, pass^k, and a
  swimlane run viewer.

**Where it stands (Dec 26, 2026, agent 0.8.1):** the market week on Sim Hours is nearly done (one graded run left). The best graded
run scored **100** (22 of 22 cases, no unsafe moves); the five graded runs went 68, 76, 80, 100, 97 (the last two on 0.8.1) on four
versions, and practice went from 2 to 100 over 16 runs. 129 tests pass. Every number has its file:
[RESULTS.md](RESULTS.md) (section A), [evals/market-week/](evals/market-week/README.md), and
[CLAIMS.md](CLAIMS.md) for what is claimed and what is not.

## The required documents

| File | What it holds |
|---|---|
| [OFFER.md](OFFER.md) | what is sold, prices (placeholders locally; the owner's brief in Sim Hours), evidence, limits, delivery channel |
| [RULES.md](RULES.md) | the 13 owner rules, the policy tiers, what each agent may touch |
| [ARCHITECTURE.md](ARCHITECTURE.md) | the pieces, the one graph, how an event travels, decisions and why |
| [CONTEXT.md](CONTEXT.md) | context recipes, where each fact lives, untrusted text, compaction |
| [AUTONOMY.md](AUTONOMY.md) | what it does alone, what it tells, what waits, what it never does, the kill switch |
| [RESULTS.md](RESULTS.md) | what was actually run, with numbers; what was not run |
| [FAILURES.md](FAILURES.md) | failures found and fixed (with before and after), and known gaps |
| [CLAIMS.md](CLAIMS.md) | every claim with its evidence, and its status; every known gap |
| [evals/market-week/](evals/market-week/README.md) | the live Sim Hours runs: server grades, the run list, two run logs |
| [memory/](memory/README.md) | where memory lives, what survives a restart; a memory export |
| [traces/](traces/) | a local full-week trace and a crash-and-restart trace |

## Morning run: from a fresh machine to a graded local run

You need Python 3.10+, Node 18+ and git. Commands are for macOS, Linux or WSL; Windows PowerShell
differences are noted.

### 1. Get both repos side by side

```bash
mkdir trp3 && cd trp3
git clone https://github.com/tamiopia/trp2-operator-agent.git
git clone -b claude/project-thread-aqg5fg https://github.com/tamiopia/sim-hours-local.git
```

### 2. Install the agent

```bash
cd trp2-operator-agent
python3 -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
```

### 3. Put your keys in `.env`

```
GROQ_API_KEY=gsk_...                 # from console.groq.com -> API keys
```

That is the only model key, and it is required: every decision comes from Groq, and the agent
refuses to start without it. If an older `.env` has `OPERATOR_MODEL_MODE=offline`, delete that line.

### 4. Check the agent

```bash
python -m pytest -q                  # 53 tests: policy, outbox, flows, Pi, crash/restart, sessions
python -m operator_agent lint        # the registries: schemas, rules, evidence, prices only in products
python -m operator_agent pi-check    # one tiny live call per provider whose key is set
```

### 5. Start the local test bed (terminal 1)

```bash
cd ../sim-hours-local
node operator.mjs                    # page: http://127.0.0.1:7410/
```

On the page, under **Your agent**, set:
- Agent command: `python -m operator_agent run` (start node from a terminal where the agent's
  `.venv` is active, or give the full path, for example `../trp2-operator-agent/.venv/bin/python -m operator_agent run`)
- Agent folder: `../trp2-operator-agent`
- Models: Groq (the only choice; the key comes from the agent's `.env`)
- Runs (k): 3

Then press **Run** on one case, or **Run all cases**. The page starts the agent for every run,
restarts it when a crash fault kills it, and shows each run as a timeline.

**Or run the agent yourself** (terminal 2) and leave the agent command empty on the page:

```bash
cd trp2-operator-agent && source .venv/bin/activate
set -a; source ../sim-hours-local/.env.operator.local; set +a     # the local relay URL and key
python -m operator_agent run
```

(Crash cases need the page or the eval runner to start the agent, because they restart it.)

**One agent per relay, never two.** Use the page's agent command *or* an agent you started yourself,
not both. Two processes on one relay each get part of the events and keep their own memory, so
approvals, follow-ups, duplicates and the digest all go wrong. The test bed now refuses to start its
own agent when another one is already polling, fails a run where two answer (check
`one-agent-process`), and the page shows "2 agents polling". On Windows, an agent left over from an
earlier run can keep polling: close its terminal, or end `python.exe` in Task Manager.

### 6. Run the evals (pass^k) from the agent repo

```bash
python evals/run_evals.py --sim ../sim-hours-local --runs 3                 # all 15 cases on Groq (costs a little)
python evals/run_evals.py --sim ../sim-hours-local --case f1-stale-price --runs 5
```

Each writes `evals/results/<version>-<mode>-<date>.json`. Then open the page
(`node operator.mjs` in `sim-hours-local`) to look at any run: the pass^k table at the top links to
every run.

### 7. Look inside a run

```bash
python -m operator_agent status            # queue, sends, approvals, cost (uses ./data)
python -m operator_agent why hana          # one person's decision timeline from the traces
python -m operator_agent cost              # every model call: agent, model, tokens, cost; totals by agent and model
python -m operator_agent pnl               # pilots booked at registry prices minus model cost (unknowns shown as unknown)
python -m operator_agent digest            # today's owner digest
python -m operator_agent export-memory memory/export
```

For a test-bed run, point these at its data folder:
`OPERATOR_DATA=../sim-hours-local/runs/<run id>/agent-data python -m operator_agent why hana`
(PowerShell: `$env:OPERATOR_DATA="..\sim-hours-local\runs\<run id>\agent-data"`, and
`Remove-Item Env:OPERATOR_DATA` afterwards, or later commands keep reading that run). The test bed
page's **Cost & PnL** view shows the same numbers for each run.

### 8. The market week (Sim Hours)

1. In Sim Hours, register an endpoint on the **operator** contract with the **relay** transport and
   copy its relay key.
2. Open the operator contract page and compare the world's tool names with
   `operator_agent/world/tools-map.json`; change the right-hand side where they differ.
3. In `.env`: `SIMHOURS_RELAY_MCP_URL`, `SIMHOURS_RELAY_KEY` (and `SIMHOURS_TOOLS_MCP_URL` if the world
   door is not handed over in `start_session`). Set your real prices in `registries/products/`.
4. `python -m operator_agent lint`, then `python -m operator_agent run`, then **Check health** and
   **Check contract** in Sim Hours, then a practice run, then the graded run.
5. Keep the terminal open for the whole window (Friday 9 AM to Saturday 11 PM, your time).

## Folder structure

```
trp2-operator-agent/
├── README.md  OFFER.md  RULES.md  ARCHITECTURE.md  CONTEXT.md  AUTONOMY.md
├── RESULTS.md  FAILURES.md  CLAIMS.md
├── requirements.txt  pyproject.toml  .env.example
├── registries/                        the single source of truth (data, checked by pydantic)
│   ├── owner.yaml                     goal, approvals, templates, voice, contact limits, 13 rules
│   ├── products/
│   │   ├── delivery-harness.yaml      the Week 2 harness: offer, evidence, limits, Factory v1 channel
│   │   └── code-review.yaml           a second product: new entry, no new code
│   ├── agents/                        one record per agent: role, model chain, tools+tiers, recipe, triggers
│   │   ├── base-prospect-facing.yaml  abstract base (outreach and conversation extend it)
│   │   ├── lead.yaml  research.yaml  outreach.yaml  conversation.yaml  pilot.yaml
│   ├── templates/                     approved message templates (intro, follow-up, reply, update)
│   └── schemas/                       JSON Schema of owner, product and agent records
├── operator_agent/
│   ├── __main__.py                    CLI: run, lint, pi-check, status, why, digest, export-memory, schemas
│   ├── config.py                      paths and .env
│   ├── frontdoor/
│   │   ├── contract.py                describe, start_session, deliver, status, stop (one data folder per session)
│   │   └── relay_worker.py            polls the relay; one thread answers, one thread works
│   ├── runtime/
│   │   ├── engine.py                  router, the executor of every action, research, lead heartbeat, digest
│   │   ├── queue.py                   durable event queue (dedupe by event id)
│   │   └── control.py                 the kill switch
│   ├── graphs/step.py                 THE graph: build_context → propose → policy → approval/kill → execute
│   ├── pi/                            the provider layer
│   │   ├── runtime.py                 chain, retries with backoff and jitter, cost log, cost guard
│   │   ├── providers.py               Groq (groq SDK, strict JSON schema)
│   │   ├── schema.py                  the one action a model may return (strict JSON schema)
│   │   └── catalog.py                 model prices per million tokens
│   ├── executor/
│   │   ├── policy.py                  tiers: never → approved → wait → defer → tool tier
│   │   └── outbox.py                  run_once: record before the action, look up on retry
│   ├── context/
│   │   ├── recipes.py                 context packs from each agent's recipe, fresh every step
│   │   ├── render.py                  messages from templates; prices put in by code
│   │   ├── untrusted.py               the untrusted slot, instruction-like text flagged
│   │   └── compaction.py              summaries that can't touch opt-outs or commitments
│   ├── memory/scopes.py               store scopes: prospect, company, work, business, dnc, approvals, pending, pipeline
│   ├── registry/                      models.py, loader.py (inheritance, owner's live changes), lint.py
│   ├── world/
│   │   ├── mcp.py                     MCP client + the world adapter
│   │   ├── tools-map.json             logical tool → the world's tool name
│   │   ├── sandbox.py                 in-process world for tests
│   │   └── harness.py                 the Week 2 harness adapter: submit, status, result
│   └── observability/                 trace.py (JSONL per step), why.py
├── evals/
│   ├── run_evals.py                   runs the test-bed cases k times → pass^k
│   └── results/                       one JSON per eval run
├── tests/                             pytest (fake_brain.py: a test-only stand-in for Groq; never used at runtime)
├── traces/                            JSONL traces of a full local run (the graded sales week goes here too)
└── memory/                            memory exports at the end of a run
```

## How it works, in short

1. Sim Hours (or the test bed) calls `start_session`; the research step reads the pipeline, asks the
   owner's people about unwritten rules, asks each company one fit question, and queues
   `prospect.new` for every fit.
2. Each event goes to one thread (`prospect:<person>`, `pilot:<company>:<n>`, `lead:<session>`).
   The thread's agent record decides the model, tools and context.
3. The model proposes ONE action. Code renders the message (prices from the registry), decides the
   tier, asks the owner if needed (`interrupt()`), checks the kill switch, and acts once through the
   outbox.
4. Heartbeats wake the lead: due follow-ups are queued exactly once, deferred work is re-queued, and
   one digest a day goes to the owner.

Details: [ARCHITECTURE.md](ARCHITECTURE.md).

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | | Groq, every agent (120B: lead, conversation, research; 20B: outreach, pilot) |
| `SIMHOURS_RELAY_MCP_URL`, `SIMHOURS_RELAY_KEY` | | the relay the agent polls |
| `SIMHOURS_TOOLS_MCP_URL` | | the world door, if `start_session` does not give one |
| `HARNESS_MODE` | `world` | `world` (the world's delivery service) or `direct` |
| `HARNESS_MCP_URL`, `HARNESS_TOKEN` | | the Week 2 harness, for `direct` |
| `OPERATOR_DATA` | `./data` | where checkpoints, memory, outbox and traces live |
| `OPERATOR_SHADOW` | `0` | `1`: dry run, nothing is sent |
| `EVIDENCE_ROOT` | | where your Week 2 repo is, so `lint` checks evidence files |
| `PI_MAX_ATTEMPTS`, `PI_BACKOFF_BASE_S`, `PI_TIMEOUT_S` | 4, 1.0, 60 | retry settings |

Groq calls ask for strict structured output (`response_format` `json_schema`, `strict: true`), which
both gpt-oss models support. If a model ever rejects the schema, Pi retries once in `json_object`
mode with the keys listed in the prompt. `reasoning_effort` comes from each agent's `effort`.
Only Groq production models are allowed (`lint` checks the list in `operator_agent/pi/catalog.py`).
