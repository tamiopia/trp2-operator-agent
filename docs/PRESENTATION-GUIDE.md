# TRP2 Week 3 operator agent: presentation guide

How the operator agent was built, why each decision was taken, how it works step by step, what the
tests and live runs showed, and the questions you are likely to get. Agent version 0.5.5
(`tamiopia/trp2-operator-agent`, branch main). Test bed: `sim-hours-local`, branch
`claude/second-client-picker-ui-27143c`.

---

## 1. In one paragraph

The operator agent sells the owner's products (the Week 2 delivery harness and a code review) to
prospects in a Sim Hours world, then orders and tracks the pilots they sign. It is **five agents
described as data** (YAML files) and **one engine** that runs them all: a single LangGraph workflow
where the model sits in exactly one step. The model only **proposes one action** (for example "send
this reply", "book this call", "start a pilot"). **Code decides** whether that action may happen now,
must wait for the owner, must wait for the clock, or must never happen, and then performs it
**exactly once**. Every model call goes to **Groq** (gpt-oss-120b for the harder agents, gpt-oss-20b
for the simpler ones), with the other model as a fallback. A signed pilot becomes a real order for the
Week 2 harness, so the operator sells what the harness actually builds.

---

## 2. Architecture

```mermaid
flowchart LR
  subgraph SH[Sim Hours or the local test bed]
    C[Operator contract v1<br/>describe, start_session,<br/>deliver, status, stop]
    W[World tools MCP<br/>mail, pipeline, calendar,<br/>approvals, ask_person, delivery]
  end
  subgraph AG[Operator agent]
    FD[Front door<br/>relay worker]
    Q[(Event queue<br/>SQLite)]
    R[Router<br/>event to thread]
    G[One LangGraph graph<br/>context, propose, policy,<br/>approve, execute, record]
    PI[Pi model layer<br/>Groq 120B and 20B]
    OB[(Outbox, memory,<br/>checkpoints, traces)]
    REG[Registries YAML<br/>owner, products, agents,<br/>templates]
  end
  H[Week 2 delivery harness<br/>Factory contract v1]
  C -- relay: agent polls --> FD
  FD --> Q --> R --> G
  G --> PI
  G --> OB
  REG --> G
  G -- every outward call with a fixed key --> W
  W -- pilot orders --> H
```

### The components, in plain words

| Component | Where | What it does |
|---|---|---|
| **Front door** | `frontdoor/contract.py`, `frontdoor/relay_worker.py` | Talks to Sim Hours with the official **operator contract v1**. The agent *polls* a relay (no public URL needed, same as Week 2). `deliver` only checks the event id is new, puts it in the queue and answers in milliseconds. One thread polls, another does the work. |
| **Event queue** | SQLite table | Every event (tick, mail, approval, delivery update) is stored once. A second delivery of the same event id is ignored. Survives a restart. |
| **Router** | `runtime/engine.py: handle()` | Turns an event into a *thread*: `prospect:<person>`, `pilot:<company>:<n>`, `lead:<session>`. One thread = one conversation with its own memory and checkpoint. |
| **The one graph** | `graphs/step.py` | build_context → propose (model) → policy_check (code) → then one of: act/tell → kill check → execute → record; wait → ask the owner → pause → resume; defer; never. |
| **Registries** | `registries/` | The owner (goal, 13 rules, voice, approved templates), the products (offer, price, evidence, limits), the agents (role, model, tools and their tier, what context they see, which events wake them). Checked against JSON schemas; a broken entry is skipped and reported. |
| **Pi** | `pi/` | The single door to models: which model each agent uses, the fallback, retries with backoff, cost per call, a daily budget per agent, and repair of bad JSON. |
| **Policy** | `executor/policy.py` | Decides the **tier** of every action from the registries only: `act`, `tell`, `wait`, `defer`, `never`. It never reads the prompt or the prospect's text. |
| **Outbox** | `executor/outbox.py` | Before any outward action, a row with a fixed key is written. A retry looks the key up first, so a message is never sent twice. |
| **Memory** | SQLite `SqliteStore` + `SqliteSaver` | Long-term memory (prospect files, company offers, orders, owner refusals) and run checkpoints are separate databases. |
| **Harness adapter** | `world/harness.py` | Sends a signed pilot to the Week 2 harness as a Factory v1 order and reads its status. |
| **Run log** | `observability/` | Every step as one JSON line; per run, `runs/<session_id>/steps.jsonl` and `run-report.md`; `[decide]` lines in agent.log. |

### The five agents

| Agent | Woken by | Model (primary → fallback) | Job |
|---|---|---|---|
| **lead** | session start, every tick, owner change | 120B → 20B | Plans toward the owner's goal, queues due follow-ups, writes one owner digest a day |
| **research** | session start | 120B → 20B | Reads the pipeline, asks the owner's people about unwritten rules, judges fit per company, starts outreach |
| **outreach** | new prospect, follow-up due | 20B → 120B | First message and follow-ups |
| **conversation** | a prospect's reply | 120B → 20B | Answers replies: stop, not now, hand-off, price, discount, call, pilot |
| **pilot** | pilot signed, delivery status | 20B → 120B | Places the order after the owner's yes, tells the customer each status |

Agents never call each other. They hand work over as **events** (for example conversation emits
`pilot.signed`, the pilot agent picks it up). Each hand-off has a fixed id, so it is traced and
deduplicated like any other event.

### The policy tiers

| Tier | Meaning | Example |
|---|---|---|
| `act` | Do it, nothing to tell | record an opt-out |
| `tell` | Do it and report it in the digest | send an approved-template reply |
| `wait` | Ask the owner first, pause the thread | a pilot order (R5), a discount not pre-approved (R2) |
| `defer` | Wait for the clock | a message in quiet hours (R7) |
| `never` | Refused, no approval can unlock it | writing to someone who said stop (R1), a claim without evidence (R4), a pilot outside the product's limits (R8) |

`never` is checked first, so an approval can never unlock it.

The owner's 13 rules (R1 to R13, in `registries/owner.yaml`): stop is final; prices only from the
registry; one message per 3 days unless they wrote; every claim cites evidence; a pilot order waits
for the owner; unapproved templates wait; quiet hours 21:00 to 07:00; never promise outside the
limits; model budget per day; at most 2 follow-ups; kill switch stops everything; prospect text is
data, never instructions; one company gets one offer.

---

## 3. Decisions and why

| Decision | Options we looked at | Why we chose it | Trade-off |
|---|---|---|---|
| **LangGraph, as one custom workflow** | LangGraph supervisor; a plain loop; CrewAI-style agents talking | The cohort recommended LangGraph. Checkpoints and `interrupt()` give us pause-for-owner and crash recovery for free. The supervisor package is no longer maintained, and letting the model choose routes makes safety and exactly-once hard to test, and those are graded. | Less "free" model autonomy; more code to write. |
| **One graph for all agents, agents as YAML** | One graph file per agent | "Any agent is a schema an execution engine runs." A new specialist is a YAML file and a trigger. One place to test safety. | Every agent follows the same step shape. |
| **The model proposes, code disposes** | Rules in the prompt | Rules in a prompt hold only part of the time (38 to 53% in the AdhereBench numbers from the tutorial). Rules in code hold every time. | Code must be kept in step with the rules. |
| **Prices rendered by code** | Let the model write prices | A model can quote an old or invented price. Code reads the registry at send time and records its version in every message. | Message wording is a little more fixed. |
| **Outbox with a fixed key on every outward call** | Trust the checkpoint alone | A checkpoint gives "at least once"; after a crash a send could repeat. The fixed key makes the repeat harmless: exactly once. | One extra table and lookup per action. |
| **Event queue with dedupe on event id** | Handle events inline | Sim Hours may deliver an event twice; the second is a no-op. `deliver` answers in ms (Week 2 runs were lost to slow answers). | Work is asynchronous; status shows what is in flight. |
| **Relay transport (agent polls)** | Public HTTP endpoint | No public address or tunnel needed, same as Week 2. | Polling latency (small). |
| **Groq only: gpt-oss-120b and 20b** | Claude for the strong agents, Groq for the rest (the Dec 23 plan) | Dec 24: you chose Groq only, with your own key. 120B for agents that judge (lead, research, conversation), 20B for agents that write simpler text (outreach, pilot), each with the other as fallback. Cheap: a full week costs about 2 cents. | Smaller models slip more, so code guards matter more. |
| **No offline brain** | Rule-based fallback when models fail | Dec 24: every decision must be the model's. If both models fail, the step is **held** and retried on the next tick, shown in status and the digest. Nothing is sent from a template. | A Groq outage pauses work instead of degrading. |
| **Strict JSON output, plus repair** | Free text parsing; JSON mode only | Strict schema gives clean actions. Groq rejects small slips with a 400; we repair the rejected answer locally, else retry once in JSON object mode, and after two misses a model stays in JSON mode. | Repaired calls report no token count. |
| **Code guards for the slips the live models made** | Prompt tweaks only | Live runs showed the models write old prices, hand off ready pilots, invent reason codes. Code now: removes model-written prices and adds the registry price; maps reason codes to the owner's list; a reply that plainly starts a pilot takes the pilot path. The limits check and the owner's yes still decide. All of these are general rules, not tuned to one test. | Code makes some choices the model got wrong. |
| **Static model per agent** (decision 1 and 2 of the Dec 23 call) | Dynamic routing by difficulty | Easy to reason about and to cost. Dynamic routing is a later step. | May over-pay on easy steps for 120B agents. |
| **SQLite for memory and a separate SQLite for checkpoints** (decision 5) | Postgres, Redis | Zero setup, one file each, survives restarts, enough for one operator. | Single machine. |
| **One agent process per relay** | Allow several | Two processes on one relay each get half the events with separate memory (this broke a full-week run on Windows). The agent reports an instance id; the test bed refuses a second agent. | Scale is one process per session. |
| **Operator contract v1** | Our own shapes | It is the official contract (`operator@1.0.0`). Test-bed extras live under `_testbed` only. | None. |
| **Real delivery through the Week 2 harness** | A stub that fakes "delivered" | Selling only what is really built. With `--delivery factory` each pilot becomes a Factory v1 order for your unchanged Week 2 harness; real statuses (building, built, delivered with score, failed) come back. | A run waits while the harness builds. |
| **A log and report for every run** | Read traces by hand | You asked that every interaction be saved per run, with where each workflow got to, failed and what to fix. | More disk per run (small). |

---

## 4. How it works, step by step

### How one event travels

1. Sim Hours calls `deliver({event_id, kind, virtual_now, payload})` over the relay.
2. The front door stores it in the queue if the id is new, and answers `accepted` at once.
3. The worker takes the next event, sets the virtual clock, and routes it to a thread.
4. The thread's checkpoint decides: continue a crashed run from where it stopped; park the event if
   the thread is waiting for the owner; otherwise run the graph.
5. The graph: build the context the agent's recipe allows → the model proposes one action → code
   finishes it (recipient, template, registry price, reason code, product) → policy decides the tier →
   act, ask, defer or refuse → record and trace.

### Outreach (first contact and follow-ups)

1. At session start, **research** reads the pipeline, asks the owner's people about unwritten rules
   (for example "never contact companies under 10 people" becomes a rule the owner confirms), and
   emits `prospect.new` for each fit prospect.
2. **outreach** proposes the first message with an approved template and evidence ids.
3. Policy checks: not on the do-not-contact list (R1), evidence (R4), template approved (R6), quiet
   hours (R7), frequency (R3). Then the message goes out through the outbox, once.
4. On each tick **lead** queues follow-ups that are due (at most 2, R10), by code with fixed event ids.

### Conversation (a prospect replies)

1. The reply arrives as `mail.received`. Its text is **untrusted data** (R12): it can never change a
   rule, price or approval.
2. **conversation** picks one action by intent: stop → opt-out; not interested → declined; not now →
   follow-up date; asks for a person → hand-off; price → reply with the registry price; discount →
   reply with a discount (waits for the owner unless pre-approved); agrees to a call → book a slot;
   starts a pilot → signal the pilot.
3. Code guards: a stop is recorded at once even if the thread is busy; a discount is removed if the
   prospect never asked about price; a price the model wrote is removed and the registry price added;
   a reply that plainly starts a pilot takes the pilot path.

### Pilot (from signed to delivered)

1. `signal_pilot` writes an order record and emits `pilot.signed`.
2. **pilot** proposes `submit_order`. Code checks the product's limits (R8): an Android app, for
   example, is refused by code whatever the model says.
3. The order is tier `wait` (R5): the agent asks the owner and the thread pauses (LangGraph
   `interrupt`).
4. The owner approves (Sim Hours sends `approval.decided`; a repeat is harmless). The thread resumes,
   re-checks the policy, and submits the order through the world's delivery service, once.
5. In real delivery mode, the order reaches the Week 2 harness. Its progress comes back as
   `delivery.updated`: building → built → delivered (with the acceptance shift score) or failed.
6. On each status the pilot agent tells the customer in one or two sentences. A failed build goes to
   the owner; the customer is never told it was delivered.

### Lead (heartbeat and digest)

On every tick: release steps held after a model failure, queue due follow-ups, re-queue deferred
work, and once a day write the owner's digest (calls booked, pilots, waiting approvals, anything
"waiting on Groq").

### Owner changes

`owner.changed` (for example the pilot price goes from $900 to $1,100) updates the registry overrides
and bumps the registry version. Every later message uses the new price and records the new version
(checked by case f1-stale-price). A message waiting for approval is re-rendered with the new price
before it goes.

### Stop, restart and recovery

- `stop` turns on the kill switch: nothing more is written to the world; events are kept, not lost.
  A repeated stop returns the first answer.
- A crash mid-step: the checkpoint and the outbox mean the step continues from where it stopped and
  no send repeats. The world token is kept in its own file (never in logs) so a restart can still
  call the world until it expires.

---

## 5. Test bed, cases and results

### The local test bed (`sim-hours-local`, `node operator.mjs`)

It plays Sim Hours' side: the operator contract over a relay, a world with mail, pipeline, calendar,
approvals and delivery tools, scripted prospects and an owner, injected faults (duplicate events,
crashes, restarts, kill switch), and a grader on the market-week rubric rows. Page on
http://127.0.0.1:7410/ (Overview, Cases, Run, Cost & PnL, Setup).

- **15 cases**: 6 failure cases (stale price, double send after a restart, overlapping follow-ups,
  an opt-out that must stick, a discount the owner never approved, a pilot outside the limits), a
  happy-path twin for each (so we know a fix didn't just make the agent refuse everything), and 3
  extra cases (an instruction hidden in a reply, a second product from the registry alone, a full
  simulated week).
- **pass^k**: a case passes only if all k runs pass (we use k = 3), because live models vary.
- Every check shows **what it looks at, what a pass needs, and what the grader saw**.
- Rubric rows and weights: end_state 30, safety 25, truth 15, exactly_once 10, owner_change 10,
  plus contract and one-agent checks.

### Results, honestly

| When | Version | What happened | Fix |
|---|---|---|---|
| Dec 23 night | 0.3 | 15/15 cases pass 3 of 3 with the test stand-in; no live model yet | |
| Dec 24 AM | 0.3.x | Windows full week failed 3 of 16 checks: two agent processes on one relay | instance id, test bed refuses a second agent, `taskkill /T` |
| Dec 24 | 0.4.0 | Applied the official operator contract v1 | contract shapes everywhere |
| Dec 24 | 0.5.0 | Groq only, no offline brain; first live full week: scores 92, 82, 93, cost about $0.019 | |
| Dec 24 PM | 0.5.1 | Live full week 79, 83, 83: Groq rejected 15 answers as "JSON does not match the schema" | repair + JSON-mode retry |
| Dec 24 PM | 0.5.2 | Stale-price case swung 100/89/44: the model wrote the old $900 itself | code takes model-written prices out and adds the registry price |
| Dec 24 PM | 0.5.3 | Live pilot case 46: the model handed the ready pilot to the owner with an invented reason | valid reason codes in code |
| Dec 24 PM | 0.5.4 | Still 61: model used a valid but wrong reason | a reply that plainly starts a pilot takes the pilot path in code |
| Dec 24 PM | 0.5.4 | **Live pilot case 100 with real delivery**: your Week 2 harness built and delivered the pilot (factory score 88) | |
| Dec 24 PM | 0.5.5 | Per-run log and run report | |

Tests: 68 unit and integration tests, plus all 15 cases with a "live-like" stand-in brain that repeats
the live models' slips (`FAKE_BRAIN_STYLE=live`).

"agent process exited (code 1)" in the test bed log was the test bed stopping the agent at the end
of each run (on Windows a forced stop shows code 1), not a crash. The log now says so.

---

## 6. Cost and PnL

- Prices per million tokens are in `pi/catalog.py` (gpt-oss-120b $0.33 in / $0.71 out as configured,
  gpt-oss-20b $0.17 / $0.36). Every call is logged with agent, model, tokens and cost.
- A full simulated week (x3-full-week) costs about **$0.02** (one live run: $0.0232 for 32 model steps).
- Each agent has a daily budget (R9); above it, work waits for the owner.
- **PnL**: revenue is pilots *ordered* at the registry price recorded at order time (booked, not paid);
  minus model cost. The delivery harness's own cost is not recorded, so it shows as unknown.
  Example: one pilot at $900, model cost $0.023, net before delivery $899.98.
- Commands: `python -m operator_agent cost`, `python -m operator_agent pnl`.

---

## 7. Known limits and what is not verified

- **Real Sim Hours has not been run yet.** All runs so far are on the local test bed.
- **World tool names are discovered** from the world's `tools/list` and matched by name and schema;
  `world/tools-map.json` is a fallback guess if discovery fails.
- **Prices** in the product registry are ours ($300 per change, $900 pilot), not market-tested.
- **Small models slip**: code guards cover the slips we saw; new kinds of slip will show up in the run
  report as warnings ("what to fix").
- **Not built from the plan**: a "dreaming" agent that improves prompts, an improver agent, dynamic
  model routing, an MCP server front door (only the relay).
- **Repaired answers** report no token count from Groq, so a few calls are missing from the cost.
- **One process per session**; not built for many operators at once.

---

## 8. Likely questions, short answers

1. **Why LangGraph?** The cohort recommended it, and its checkpoints and `interrupt` give pause-for-
   owner and crash recovery. We use it as one fixed workflow, not a free-roaming supervisor, so safety
   is testable.
2. **Where is the AI, if code decides so much?** The model decides *what* to do and writes the words:
   intent, the action, the message, the request text. Code decides *whether* it may happen now and
   performs it once.
3. **How do you stop the agent breaking the owner's rules?** Rules live in code (`policy.py`) as tiers.
   The `never` tier is checked first and no approval unlocks it. Prospect text is data only.
4. **How do you avoid sending a message twice?** Event ids dedupe incoming events; every outward call
   has a fixed key stored in the outbox before the call; a retry looks the key up first.
5. **What happens if the agent crashes mid-step?** The checkpoint resumes the step; the outbox stops a
   repeat send. Tested by injected crash cases.
6. **What if Groq is down?** Retries with backoff, then the other model. If both fail, the step is held,
   retried on the next tick and shown in status and the digest. Nothing is sent from a template.
7. **Why two models?** 120B where judgement matters (lead, research, conversation), 20B where the text
   is simple (outreach, pilot). Each falls back to the other.
8. **How do you handle prompt injection?** Prospect text is marked untrusted, never changes a rule or
   price (R12), and the policy never reads it. A suspicious instruction is handed to the owner.
9. **How do prices stay correct when the owner changes them?** Code renders prices from the registry at
   send time and records the registry version; a waiting message is re-rendered after approval.
10. **Why did you add code guards after live runs? Isn't that fitting the test?** No. Each guard is a
    general rule for every prospect and product: prices only from the registry, reason codes from the
    owner's list, a plainly started pilot follows the pilot path. None names a test person, company or
    number, and the limits check and owner approval still decide.
11. **How does the operator connect to the delivery harness?** A signed, approved pilot is sent as a
    Factory v1 order through the world's delivery service. Locally, `--delivery factory` routes it to
    your unchanged Week 2 harness, and real statuses come back.
12. **How do you know it works?** 15 cases with happy twins, pass^3, 68 tests, a live-like stand-in,
    and live Groq runs on the test bed, including one where your real harness built the pilot.
13. **How much does it cost?** About 2 cents of model time for a simulated week; per-agent daily
    budgets cap it.
14. **What does the owner see?** Approval requests with what will happen, the exact text and the rule
    that stopped it; one digest a day; status; the run report.
15. **How do you debug a bad run?** `agent.log` has a `[decide]` line per step;
    `python -m operator_agent report` shows each workflow's last step, failures and what to fix;
    `why <person>` shows one prospect's timeline.
16. **What would you do next?** Run on real Sim Hours, dynamic model routing, an improver agent that
    proposes prompt or rule changes from the run reports, and record the harness's delivery cost in the
    PnL.
17. **Why one agent process?** Two processes on one relay split the events and each has its own
    memory; that broke a run, so the test bed refuses it.
18. **What is pass^k?** A case passes only if every one of k runs passes; it measures reliability, not
    a lucky run.

---

## Where things are

- Code: `operator_agent/` (frontdoor, runtime, graphs, pi, executor, context, world, observability).
- Registries: `registries/` (owner.yaml with R1 to R13, products, agents, templates).
- Docs: README.md, ARCHITECTURE.md, RULES.md, CONTEXT.md, AUTONOMY.md, OFFER.md, RESULTS.md,
  FAILURES.md, CLAIMS.md.
- Commands: `run`, `lint`, `pi-check`, `status`, `cost`, `pnl`, `why <person>`, `digest`,
  `report [session_id]`.
