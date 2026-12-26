# Run report: 01a2ad02-c287-77bd-aeb5-c8b9cad2de64

Inbound events 5 (mail.received 3, owner.changed 1, tick 1); model steps 0 ($0.0000); world calls 5, failed 0; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| other (engine) | 12-29T09:00 stop | 3 fail, 0 warn | the event kind or its ids are not handled: add it to engine.handle |

3 failure(s), 0 warning(s).

## Failures and corrections, in order

- FAIL  other (engine) (): an event reached no workflow. mail from someone not in the pipeline
- FAIL  other (engine) (): an event reached no workflow. mail from someone not in the pipeline
- FAIL  other (engine) (): an event reached no workflow. mail from someone not in the pipeline

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
