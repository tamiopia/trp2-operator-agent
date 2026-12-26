# Run report: 01a2b0d9-186f-75a0-8977-77d00c761e41

Inbound events 8 (mail.received 3, delivery.updated 3, owner.changed 1, tick 1); model steps 4 ($0.0037); world calls 28, failed 2; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| pilot p1:1 | 12-23T09:00 execute submit_order | 0 fail, 1 warn | the conversation/pilot instructions are not followed by this model |
| prospect p1_cto | 12-23T09:00 execute signal_pilot | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect p2_ops | 12-24T17:00 execute mark_opt_out | 0 fail, 0 warn | nothing |
| prospect p3_sec | 12-25T09:00 execute handoff_to_owner | 0 fail, 0 warn | nothing |

0 failure(s), 2 warning(s).

## Failures and corrections, in order

- WARN 12-23T09:00 pilot p1:1 (pilot): the model did not take the pilot path; code did. out_of_scope
- WARN 12-23T09:00 prospect p1_cto (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
