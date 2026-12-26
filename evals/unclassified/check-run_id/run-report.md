# Run report: check-run_id

Inbound events 1 (check-kind 1); model steps 0 ($0.0000); world calls 1, failed 1; stopped by Sim Hours.

| Workflow | Last step reached | Problems | What to fix |
|---|---|---|---|
| other (engine) | 01-05T08:00 stop | 4 fail, 0 warn | Sim Hours must start a new session |

4 failure(s), 0 warning(s).

## Failures and corrections, in order

- FAIL  other (engine) (): the world token expired. 
- FAIL  other (engine) (): no world token. start_session gave no operator_token and none was saved
- FAIL  other (engine) (): the step raised an error. ValueError: unknown url type: 'check-mcp_url'
- FAIL  other (engine) (): world call pipeline_list failed. unknown url type: 'check-mcp_url'

Every step of this run is in steps.jsonl next to this file (inbound events as raw_event, model calls as
propose with prompt, answer and repairs, world calls as world_call with args and result).
