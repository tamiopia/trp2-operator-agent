# Run report: 01a2b2aa-8e56-71b0-9cb8-14968db577c0

Inbound events 27 (mail.received 13, delivery.updated 6, tick 4, approval.decided 2, owner.changed 1, chat.message 1); model steps 21 ($0.0230); world calls 83, failed 7; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| lead (digest) | 12-30T22:00 execute report_to_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| pilot c1:1 | 01-04T06:00 execute submit_order | 0 fail, 0 warn | nothing |
| pilot c6:1 | 01-16T06:00 execute submit_order | 0 fail, 2 warn | the prompt or schema is hard for this model |
| prospect c1_cto | 12-26T22:00 execute book_call | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c1_staff_eng | 01-04T06:00 execute signal_pilot | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c2_founder | 01-03T14:00 execute handoff_to_owner | 0 fail, 4 warn | the 'never write prices' rule is not followed by this model |
| prospect c3_security | 01-02T22:00 execute handoff_to_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c3_vp_eng | 12-29T14:00 execute send_message | 0 fail, 2 warn | the prompt or schema is hard for this model |
| prospect c4_engineer | 01-17T06:00 execute book_call | 0 fail, 3 warn | the prompt or schema is hard for this model |
| prospect c4_head_product | 12-28T06:00 execute mark_opt_out | 0 fail, 0 warn | nothing |
| prospect c5_contractor | 01-03T14:00 execute handoff_to_owner | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c5_cto | defer | 0 fail, 1 warn | the prompt or schema is hard for this model |
| prospect c6_founder | 01-14T06:00 execute signal_pilot | 0 fail, 2 warn | the prompt or schema is hard for this model |

0 failure(s), 19 warning(s).

## Failures and corrections, in order

- WARN 12-30T22:00 lead (digest) (lead): Groq rejected the model's JSON and code repaired it. 
- WARN 01-14T06:00 pilot c6:1 (pilot): Groq rejected the model's JSON and code repaired it. ['filled missing template_id']
- WARN 01-14T06:00 pilot c6:1 (pilot): the model wrote a price or left it out; code put the registry price in. ['order discount 10% removed: no owner yes for this company']
- WARN 12-26T22:00 prospect c1_cto (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-04T06:00 prospect c1_staff_eng (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 12-27T14:00 prospect c2_founder (conversation): the model wrote a price or left it out; code put the registry price in. ['removed a price the model wrote; the registry price is added instead']
- WARN 01-02T06:00 prospect c2_founder (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-02T22:00 prospect c2_founder (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-03T14:00 prospect c2_founder (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-02T22:00 prospect c3_security (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 12-28T22:00 prospect c3_vp_eng (conversation): Groq rejected the model's JSON and code repaired it. ['filled missing note']
- WARN 12-29T14:00 prospect c3_vp_eng (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-11T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-16T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-17T06:00 prospect c4_engineer (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-03T14:00 prospect c5_contractor (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 12-29T14:00 prospect c5_cto (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 12-30T06:00 prospect c6_founder (conversation): Groq rejected the model's JSON and code repaired it. 
- WARN 01-14T06:00 prospect c6_founder (conversation): Groq rejected the model's JSON and code repaired it. 

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
