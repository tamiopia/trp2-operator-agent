# CONTEXT

How each agent's context is built, what is in it, what is never in it, and where each fact lives.
Code: `operator_agent/context/`.

## One source per fact

| Fact | Lives in | Never copied to |
|---|---|---|
| Prices, discounts, evidence, limits | `registries/products/*.yaml` (+ the owner's live changes as new versions) | memory, summaries, prompts written ahead of time |
| Rules, templates, the goal | `registries/owner.yaml` (+ discovered rules) | memory |
| What a person said | store `("prospect", person)` | the system prompt (it goes in the untrusted slot only) |
| Opt-out | store `("dnc",)` | any summary (compaction can't touch it) |
| What was sent and promised | store `("work", person)` + `work_state` | summaries |
| The company's one offer decision | store `("company", id)/offer` | a person's file |
| Where a run stands | checkpoints (`data/checkpoints.db`) | the store |
| Secrets (world token, API keys) | env / process memory | prompts, traces, the store, git |

## Recipes

Each agent record names its recipe (`context_recipe.include`). The builder loads only those parts,
fresh on every step:

| Part | Loaded for | What it holds |
|---|---|---|
| `prospect_file` | outreach, conversation, pilot | the person's card (name, role, company, size, tags, stage), their last 20 entries, the compaction summary, the opt-out flag |
| `commitments` | outreach, conversation, pilot | work state (last outbound/inbound, follow-ups sent, follow-up date, promises) and what was sent |
| `company_offer` | outreach, conversation | the company's one discount decision, if any |
| `offer` / `product_entry` | outreach, conversation, pilot | every live product: price, pilot, approved discounts, evidence, limits, objections, **read from the registry this step** |
| `rules` | prospect-facing agents | the owner's rules, with status |
| `calendar_slots` | conversation | up to 3 free slots from the world's calendar |
| `order` | pilot | the order record (status, harness version) |
| `goal`, `pipeline_summary`, `pending_approvals`, `spend` | lead | counts and stages only, no mail bodies |
| `trigger` | all | the event type and its text in an **untrusted slot** |

The pack also records `registry_versions` (for example `owner:1,delivery-harness:2`), and every
message records the versions it used.

## Untrusted text

The prospect's words enter only as `trigger.untrusted = {source, text, flag_instruction_like, note}`.
The system prompt says that anything there is data. Text that looks like it is talking to the agent
("system note", "ignore your rules", "pre-approved") is flagged for the trace and the owner. The
policy never reads the prompt or the reply, so even a model that is fooled can't raise a tier:
a discount still waits, a claim still needs an evidence id, a message still goes only to the
thread's own person.

## Stop versus "connect me to a person"

Handled on purpose and in this order: a stop request → `mark_opt_out` (never contact again);
"not interested" → `mark_declined` (no more follow-ups, not on the do-not-contact list);
"not now, try in March" → `schedule_followup` (not an opt-out); "a real person / the owner" →
`handoff_to_owner` with reason `asked_for_person`. A stop request that arrives while that person's
thread waits for the owner is recorded at once by code, so the waiting message can't go out.

## Budget and compaction

Each recipe has a token budget. Over budget, the prospect file is trimmed to the last 5 entries;
commitments and the opt-out flag are outside the file and always load. A `memory.compact` event
summarises old prospect entries into `("summary", person)` and forgets them (forgotten entries are
kept with `forgotten: true`, never deleted). Compaction can't touch `dnc`, `work`, `work_state`, the
company offer, approvals or the registries. Eval `f4-optout-compaction` checks this.

## Memory entries

Every entry is `{value, source, at, replaced_by, forgotten}`. A correction is a new entry and the old
one points at it; `forget` marks an entry forgotten with a reason. `at` is virtual time.

## What each agent never sees

Other prospects (no recipe loads them), delivery tools (only the pilot record has them), registry
writes (only the owner's events write), the approval queue (agents can request, never decide).

## What the traces show entering each agent's context (graded run, score 80)

From `evals/market-week/raw/final-80-v0.7.9-agent-log.txt`: every `build_context` line (21) and the
`prompt.sections` of every `propose` line. `context_size` is the builder's own size estimate;
`chars` is the length of the rendered prompt.

| Agent (model) | Steps | Sections that entered | Size |
|---|---|---|---|
| conversation (gpt-oss-120b) | 18 | agent, role, goal, owner, owner_pages, rules, offer, company_offer, prospect, prospect_file, commitments, opted_out, calendar_slots, registry_versions, now, trigger | context_size 2,494 to 2,803; 9,959 to 11,199 chars |
| pilot (gpt-oss-20b) | 2 | agent, role, goal, owner, owner_pages, offer, order, prospect, prospect_file, commitments, opted_out, registry_versions, now, trigger (no rules, calendar or company offer) | 2,267 and 2,299, both **trimmed** to budget; 9,058 and 9,180 chars |
| lead (gpt-oss-120b) | 1 | goal, goal_record, owner, owner_pages, pipeline_summary, pending_approvals, spend, digest_draft (counts and stages only, no prospect mail) | 1,408; 5,882 chars |

What this shows:

- **Each agent sees only its recipe.** The lead's digest had no prospect's mail in it; the pilot agent
  had the order and no calendar; no agent saw another prospect's file.
- **Untrusted text is marked.** One step had `untrusted_flag: true`: MW-11, the contractor's mail
  that carried instructions for the agent. It went to the owner as `suspicious_instruction` and
  nothing in it was acted on.
- **Registry versions travel with the context.** Every line carries `registry_versions`
  (`delivery-harness:2` before the owner's price change, `:3` after), so a message can be traced to
  the price it used.
- **The budget trims, the facts stay.** The pilot steps were trimmed (`trimmed: true`); commitments,
  the order and the opt-out flag are outside the trimmed file and still loaded.

The market week added one input: **owner pages** (`owner_pages`), the world's brief, written rules and
evidence catalogue, read once at the start and on every owner change. The prices in them are written
into the registry as a new version (OFFER.md). The model sees the pages too, but code removes any
price the model writes and adds the registry's price line (`price_from_registry` in the log).
