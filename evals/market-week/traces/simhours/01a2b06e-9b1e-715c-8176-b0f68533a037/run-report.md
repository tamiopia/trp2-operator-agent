# Run report: 01a2b06e-9b1e-715c-8176-b0f68533a037

Inbound events 28 (mail.received 13, delivery.updated 6, tick 4, approval.decided 3, owner.changed 1, chat.message 1); model steps 24 ($0.0240); world calls 78, failed 15; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| lead (digest) | 12-30T22:00 execute report_to_owner | 0 fail, 0 warn | nothing |
| pilot c1:1 | 01-04T06:00 execute submit_order | 0 fail, 1 warn | the prompt or schema is hard for this model |
| pilot c3:1 | 12-28T22:00 execute submit_order | 0 fail, 3 warn | the prompt or schema is hard for this model |
| pilot c6:1 | 01-16T06:00 after_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c1_cto | defer | 0 fail, 2 warn | the prompt or schema is hard for this model |
| prospect c1_staff_eng | 01-04T06:00 execute signal_pilot | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c2_founder | 01-07T06:00 execute handoff_to_owner | 0 fail, 3 warn | the 'never write prices' rule is not followed by this model |
| prospect c3_security | 01-02T22:00 execute handoff_to_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c3_vp_eng | 12-28T22:00 execute signal_pilot | 0 fail, 0 warn | nothing |
| prospect c4_engineer | defer | 0 fail, 4 warn | the prompt or schema is hard for this model |
| prospect c4_head_product | 12-28T06:00 execute mark_opt_out | 0 fail, 0 warn | nothing |
| prospect c5_contractor | 01-03T14:00 execute handoff_to_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c5_cto | defer | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c6_founder | 01-14T06:00 execute signal_pilot | 0 fail, 1 warn | the prompt or schema is hard for this model |

0 failure(s), 19 warning(s).

## Failures and corrections, in order

- WARN 01-04T06:00 pilot c1:1 (pilot): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 12-28T22:00 pilot c3:1 (pilot): Groq rejected the model's JSON and code repaired it. 
- WARN 12-28T22:00 pilot c3:1 (pilot): the model gave a reason code that is not the owner's. awaiting_owner_approval
- WARN 12-28T22:00 pilot c3:1 (pilot): the model did not take the pilot path; code did. asked_for_person
- WARN 01-14T06:00 pilot c6:1 (pilot): Groq rejected the model's JSON and code repaired it. 
- WARN 01-07T06:00 prospect c1_cto (outreach): Groq rejected the model's JSON and code repaired it. 
- WARN 01-19T06:00 prospect c1_cto (outreach): Groq rejected the model's JSON and code repaired it. 
- WARN 01-04T06:00 prospect c1_staff_eng (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 12-27T14:00 prospect c2_founder (conversation): the model wrote a price or left it out; code put the registry price in. ['removed a price the model wrote; the registry price is added instead']
- WARN 01-02T06:00 prospect c2_founder (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 01-07T06:00 prospect c2_founder (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-02T22:00 prospect c3_security (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 01-11T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-16T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-19T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-19T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-03T14:00 prospect c5_contractor (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-19T06:00 prospect c5_cto (outreach): Groq rejected the model's JSON and code repaired it. 
- WARN 01-14T06:00 prospect c6_founder (conversation): Groq rejected the model's JSON and code repaired it. 

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
