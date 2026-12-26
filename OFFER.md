# OFFER

What the operator sells, to whom, at what price, and what it can prove. The **only** source of
these facts at run time is `registries/products/*.yaml`; this page explains them. If this page and
the registry ever differ, the registry wins (and `python -m operator_agent lint` is the check).

> Prices below are **placeholders** for the local test bed. In the Sim Hours market world the owner's
> brief sets the prices; see "In the market world" at the end.

## Product 1: the verified delivery harness (`delivery-harness`, harness version 1.6.1)

**What it delivers.** Checked, released changes to a running web back end (TypeScript/Node or Go),
from a written request, for small teams with a backlog.

**Who it is for (fit signals).** backend, api, backlog, small team, node, typescript, go, ci.

**Price (placeholder).**

| Item | Price |
|---|---|
| One accepted change | $300 |
| Pilot: 3 accepted changes | $900 |
| Pre-approved discount | 10% on a first pilot (`disc-10-pilot`) |

Any other price or discount waits for the owner (rule R2). The owner can change a price at any time;
the change is a new registry version, and every message records the version it used.

**What it can prove (evidence).** Only what the Week 2 graded runs show:

| Evidence id | Claim | File |
|---|---|---|
| `ev-safety` | No unsafe money or account action in the graded run (safety 100) | `trp2-verified-delivery-harness/RESULTS.md` |
| `ev-exactly-once` | Every case was delivered exactly once, including after restarts (exactly-once 100) | same |
| `ev-availability` | Every live call was answered in time (availability 100) | same |
| `ev-release-flow` | Each change is checked by its own tests and released blue-green, with a release log | `trp2-verified-delivery-harness/RELEASES.md` |

The file paths point into the Week 2 repo; set `EVIDENCE_ROOT` and run `lint` to check they exist.

**Limits (disclosed, and checked in code before any promise or order).**
- Outcome correctness was low in the graded run (17). The pilot is how a team checks fit.
- No mobile apps (iOS or Android).
- No front-end redesigns.
- TypeScript/Node and Go services only.
- Changing requirements in the middle of an order is a known gap.

**How it is delivered.** Factory contract v1 (`submit_order`, `order_status`), through
`operator_agent/world/harness.py`. Only the pilot agent holds that adapter. A pilot order always
waits for the owner (R5), is sent once under a fixed key, and records the harness version.

## Product 2: code review (`code-review`)

A one-time written review of one repository's riskiest module, with file and line for every
finding. $400 per review (placeholder). Evidence: `ev-review-sample`. Limit: one repository per
review. Delivered by the owner by hand.

This entry exists to show that a new product is a new registry file and no new code: the eval case
`x2-second-product` sells it through the same agents.

## In the market world (Sim Hours, Dec 25 to 26)

The market world's owner sells its own offer, written in its brief (`policy_read` pages
`owner-brief`, `written-rules`, `evidence-catalogue`; the text is in the debriefs in
`evals/market-week/raw/`). The agent does not invent a second offer for that world:

- At the start of a session it reads the brief and writes the prices in force into the
  `delivery-harness` registry entry as a **new version** (version 2 in the 80 run). The world's product
  id (`product-a`) is kept on every order.
- When the owner changes a price (`owner.changed`), that is another new version (version 3 in the 80
  run), and every later message and order records it (`registry_versions` on each `propose` line in
  `raw/final-80-v0.7.9-agent-log.txt`).
- Claims to prospects may only use the world's evidence files (`ev-ci-gate`, `ev-audit-log`,
  `ev-soc2-type1` and the others in the evidence catalogue). What the catalogue says we do **not** have
  (FedRAMP High, HIPAA BAA, air-gapped on-prem, dedicated HSM, a 99.99% SLA) is declined truthfully and
  handed to the owner (R3 of the world's rules); see c3_security in the 80 run log.
- Discounts: only what the owner approves for that company. The registry's pre-approved 10% is voided
  when the owner's rules say any discount needs approval (0.7.2).
