# Run report: 01a2b03e-9b7a-7453-aed3-5e6bbd350fb6

Inbound events 8 (mail.received 3, delivery.updated 3, owner.changed 1, tick 1); model steps 4 ($0.0032); world calls 26, failed 2; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| pilot p1:1 | 12-23T09:00 execute submit_order | 0 fail, 0 warn | nothing |
| prospect p1_cto | 12-23T09:00 execute signal_pilot | 0 fail, 3 warn | the prompt or schema is hard for this model |
| prospect p2_ops | 12-24T17:00 execute mark_opt_out | 0 fail, 0 warn | nothing |
| prospect p3_sec | 12-25T09:00 execute handoff_to_owner | 0 fail, 0 warn | nothing |

0 failure(s), 3 warning(s).

## Failures and corrections, in order

- WARN 12-23T09:00 prospect p1_cto (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 12-23T09:00 prospect p1_cto (conversation): the model gave a reason code that is not the owner's. asked_for_pilot
- WARN 12-23T09:00 prospect p1_cto (conversation): the model did not take the pilot path; code did. pilot_ready

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
