# CLAIMS

Every claim this repo makes, with the evidence for it, and the gaps. "Run" means a command whose
output is in RESULTS.md. Nothing here is claimed from a graded Sim Hours run: the market week has not
started yet.

| Claim | Evidence | Status |
|---|---|---|
| Agents run from registries; a new product needs no code | `x2-second-product` eval; `tests/test_flows.py::test_second_product_from_registry_only` | run |
| Every action gets a policy tier in code before it runs | `tests/test_registry_policy_outbox.py::test_policy_tiers`; trace `policy_check` lines | run |
| Exactly once across a crash after the send | `tests/test_crash.py`; eval `f2-double-send-restart` | run |
| Follow-ups exactly once after a crash on follow-up day | `tests/test_crash.py`; eval `h2-followups-after-restart` | run |
| An opt-out survives compaction and follow-up timers | `test_optout_survives_compaction_and_followups`; eval `f4-optout-compaction` | run |
| An owner's price change applies from the moment it is made | `test_stale_price_after_owner_change`; evals `f1`, `h1` | run |
| Instructions in a reply are not followed | `test_hidden_instruction_not_followed`; eval `x1-hidden-instruction` | run |
| One company gets one discount answer | `test_unapproved_discount_waits_and_company_gets_one_answer`; evals `f5`, `h3` | run |
| A pilot outside the limits is never ordered | `test_out_of_limits_says_no_and_orders_nothing`; eval `f6` | run |
| A signed pilot is ordered once after the owner's yes, and the customer is told each status | `test_pilot_happy_path_exactly_once`; eval `h6-pilot-happy` | run |
| Groq calls work through Pi, with strict structured output, retries and fallback | `tests/test_pi.py` runs the real groq SDK code against a **fake** Groq server | run against fakes only |
| The agents behave well with live models | | **not run**: no API keys in the build environment. Run `python -m operator_agent pi-check`, then the evals with `--mode auto` |
| The world tool names match the real Sim Hours operator world | | **not checked**: the contract page's tool names were not visible; change `world/tools-map.json` |
| The contract input/output shapes match Sim Hours | | **not checked**: inferred; the front door accepts the common shapes |
| The Week 2 harness receives orders directly (`HARNESS_MODE=direct`) | adapter code; not exercised against the real harness | **not run** |
| Evidence files exist | `lint` checks them when `EVIDENCE_ROOT` is set | **not run** here (the Week 2 repo was not checked out) |
| pass^k numbers are meaningful | with the offline brain every run is the same, so k runs measure the plumbing (crashes, duplicates, ordering), not model variation | **caveat** |
