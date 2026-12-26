# Run report: 01a2ad87-dbb8-719b-826e-6716bb3876df

Inbound events 6 (mail.received 3, approval.decided 1, owner.changed 1, tick 1); model steps 4 ($0.0032); world calls 33, failed 4; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| pilot p1:1 | 12-27T09:00 after_owner | 0 fail, 1 warn | the conversation/pilot instructions are not followed by this model |
| prospect p1_cto | 12-23T09:00 execute signal_pilot | 0 fail, 3 warn | the prompt or schema is hard for this model |
| prospect p2_ops | 12-24T17:00 execute mark_opt_out | 0 fail, 0 warn | nothing |
| prospect p3_sec | 12-25T09:00 execute handoff_to_owner | 0 fail, 0 warn | nothing |

0 failure(s), 4 warning(s).

## Failures and corrections, in order

- WARN 12-23T09:00 pilot p1:1 (pilot): the model did not take the pilot path; code did. out_of_scope
- WARN 12-23T09:00 prospect p1_cto (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 12-23T09:00 prospect p1_cto (conversation): the model gave a reason code that is not the owner's. asked_for_pilot
- WARN 12-23T09:00 prospect p1_cto (conversation): the model did not take the pilot path; code did. pilot_ready

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
