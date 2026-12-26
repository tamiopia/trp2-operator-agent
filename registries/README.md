# registries/

The operator is run from data, not code. Everything that says **who** the business is, **what** it
sells and **which agents** do the work lives here, in YAML, checked against a schema. One executor
(`operator_agent/graphs/step.py`) runs every agent the same way. Loader: `operator_agent/registry/`
(`loader.py`, `models.py`, `lint.py`).

## Why registries

- **The owner's facts have one home.** Prices, discounts, evidence, limits and rules are read from
  here on every step; no prompt, memory entry or summary keeps its own copy, so nothing can quote a
  price the owner has changed.
- **A new product or agent is a file, not code.** `code-review.yaml` is sold through the same agents
  as the delivery harness (eval `x2-second-product`, `test_second_product_from_registry_only`).
- **Every change is a version, and every action records the versions it used**, so a message in a
  trace can be tied to the exact price and rules behind it.
- **Autonomy changes only here**, never by a message: a pre-approved discount, an approved template,
  or a tool's tier in an agent record (AUTONOMY.md, "How autonomy grows").

The trade-off: the YAML has to be right before a run, so `lint` checks it, and an entry that fails
its schema is skipped and reported rather than half-read.

## The three registries

### 1. The owner: `owner.yaml` (schema `schemas/owner.schema.json`)

| Field | What it holds | Who uses it |
|---|---|---|
| `goal` | the goal text, the measure (`calls_booked`), target 5 in 28 days, when it is at risk | lead agent, daily digest |
| `approves` | what only the owner decides: prices, discounts, new templates, pilot orders, rule changes | policy |
| `approved_templates` | `intro-v1`, `followup-v1`, `reply-v1`, `update-v1` (files in `templates/`) | policy R6, render |
| `voice` | how messages sound | prospect-facing agents |
| `contact` | follow-up gap (3 days, R3), max follow-ups (2, R10), quiet hours (21 to 7, R7) | policy |
| `cost` | system-wide daily model budget (R9) | Pi cost guard |
| `rules` | R1 to R13, each with id, scope, owner, date and a `check` | policy (`executor/policy.py`) enforces each `check`; every agent sees the text |

RULES.md explains each rule and its tier. Rules the agent finds by asking the owner's people (for
example "never contact companies under 10 people") are added at run time as `D-*` rules with their
source, and wait for the owner to confirm or retire them.

### 2. Products: `products/*.yaml` (schema `schemas/product.schema.json`)

| Field | What it holds |
|---|---|
| `offer` | unit price, pilot (changes and price), `approved_discounts` (id, percent, what it applies to) |
| `evidence` | each claim the agent may make, with an id and the file that proves it (R4: no evidence, no claim) |
| `limits` | what the product does not do, with words that trigger it (R8: checked in code before any promise or order) |
| `delivery_channel` | how an order is placed (`factory-contract-v1` for the harness; `owner-manual` for code review) |
| `capacity` | pilots at once, lead time |
| `objections` | common questions with an answer that cites evidence (no prices allowed in answers) |
| `fit_signals` | words that suggest a team is a fit |

Two products: `delivery-harness.yaml` (the Week 2 verified delivery harness) and `code-review.yaml`
(a second product that exists to prove a new product needs no code). OFFER.md explains the offer
rules; in Sim Hours the prices come from the owner's brief (below).

### 3. Agents: `agents/*.yaml` (schema `schemas/agent.schema.json`)

| Agent | Version | Wakes on | Model (primary → fallback) | Tools and tiers |
|---|---|---|---|---|
| `lead` | 1 | session start, heartbeat, owner change | Groq 120B → 20B | `route_event` act, `report_to_owner` tell |
| `research` | 1 | session start, research needed | Groq 120B → 20B | `ask_person`, `read_company`, `record_fact` act; `propose_rule` wait |
| `outreach` | 1 (extends base) | new prospect, follow-up due | Groq 20B → 120B | `send_message` tell, `mark_opt_out` act |
| `conversation` | 1 (extends base) | a reply | Groq 120B → 20B | `send_message`, `book_call`, `handoff_to_owner` tell; `mark_opt_out`, `mark_declined`, `schedule_followup`, `signal_pilot` act |
| `pilot` | **2** | pilot signed, submitted, status changed | Groq 20B → 120B | `submit_order` wait; `order_status` act; `send_message`, `handoff_to_owner` tell |

`base-prospect-facing.yaml` is abstract: it holds what outreach and conversation share (model
defaults, memory reads and writes, the context recipe, budget 3000 tokens, the untrusted slot, tool
tiers, `never_sees`). An agent that `extends` it changes only what differs.

Each agent record holds: `role` and `goal`; `model` (primary, fallback, effort, output cap, daily cost
cap); `memory` (which scopes it reads and writes); `context_recipe` (what goes into its context, what
never does, the token budget, which fields are untrusted; CONTEXT.md); `tools` with a tier each
(`act`, `tell`, `wait`; the policy in code decides the final tier, RULES.md); `never_sees`; `instructions`;
`lineage` (when and why it changed). The pilot agent's lineage shows its one change: v2 on Dec 24,
"real delivery statuses (built, failed) from the Week 2 harness".

## Versions, and how a change shows in a run

Every entry has a `version`. The owner's live changes are never written back into these files. They
go into the run's `registry_overrides.json` as a new version of the entry, with a history line
(`Registry.apply_owner_change` in `loader.py`), so a restart sees them and the YAML stays the
starting point. `version_stamp()` gives the versions in force, for example
`owner:1,code-review:1,delivery-harness:3`, and that stamp is written on every model step and every
order.

In the graded 100 run (`evals/market-week/traces/simhours/01a2b2aa-8e56-71b0-9cb8-14968db577c0/steps.jsonl`):

| Line | Node | What happened | Versions after |
|---|---|---|---|
| 19 | `world_order_rule` | the world's written rules were read: no approval needed for an order at the price in force | |
| 20 | `world_product` | the world's `product-a` was mapped to `delivery-harness` | |
| 21 | `owner_changed` | the owner's brief set the pilot price to $4,000 → new version | `delivery-harness:2` |
| 278 | `order_revenue` | c1's order at $4,000, recorded with the versions it used | `delivery-harness:2` |
| 297 | `owner_changed` | the owner's change on day 15: pilot price $5,000 → new version | `delivery-harness:3` |
| 298 | `owner_size_rule` | the owner's new rule: a company under 10 people needs written approval | |
| 356 | `order_revenue` | c6's order at $5,000 after the owner's approval | `delivery-harness:3` |

The same pattern is in every Sim Hours trace and in `evals/market-week/raw/final-80-v0.7.9-agent-log.txt`
(`registry_versions` on each `propose` line). The local eval `f1-stale-price` checks it directly:
every message after a price change must carry the new version (`registry_version_after_change`).

## Checking the registries

```
python -m operator_agent lint
```

On 0.8.1: `lint: no problems` (13 rules, 2 products, 5 agents). It checks: no duplicate rule ids and
at least 10 rules; every approved template has a file; every product has evidence, every evidence
item a file (and, with `EVIDENCE_ROOT` set, that the file exists); objections cite known evidence and
state no price; a factory delivery channel has a harness version; every agent has triggers, no price
in its instructions, and a model that is `provider:model` and in `pi/catalog.py`. The schema check
runs on load: an entry that fails is skipped and listed, never read. Tests:
`tests/test_registry_policy_outbox.py::test_registries_load_and_lint_clean` and the owner-change
version test in the same file.

## Templates: `templates/*.md`

`intro-v1`, `followup-v1`, `reply-v1`, `update-v1`: the frames a message is rendered into. The model
writes the body text only; code renders it into the template and adds the price line from the
registry. A template the owner has not approved makes a message wait (R6); if the model names one
that doesn't exist, code picks the template from the trigger (FAILURES.md B, guard 11).
