# How the agent finds a world's tools (0.6.0)

At the first world call of a run the agent reads `tools/list` and picks one tool for each need it has
(`operator_agent/world/mcp.py`, `NEEDS`). Nothing names one world:

- a test-bed name (`mail_send`, `pipeline_list` ...) is used as before, with the test bed's arguments;
- otherwise a tool is scored on words in its name (strong) and description (weak), the input fields it
  takes, and whether it reads or writes (annotations first, then its verb). A read need never gets a
  write tool, and one world tool serves one need.

Every call is then shaped by the chosen tool's input schema: only fields it lists are sent, with the
agent's values under the names it uses (`lead_id` or `person_id`, `slot`, `reason`, `text` ...), money
in cents where the field says so, and the outbox's stable `idempotency_key` on every write. An outage
(`service_unavailable`, 502/503/504) is retried with the same key.

What the agent does with a CRM-style world, when the tools exist:

| need | what happens |
|---|---|
| lead list (+ lead read) | leads become companies and people; an opted-out lead is never contacted |
| stage update | each stage change with a reason; `pilot_ordered` only after an accepted order |
| approvals | request with amount, reason, subject; the world's `approval_id` is kept; a decision comes by event or by polling on each tick; a yes is mirrored to the CRM's approval ledger |
| discounted reply | the CRM takes a quote with a live approval_id first (from the owner's yes, or the world's written-policy discount tool); if it refuses, the reply goes at the registry price |
| order | pre-flight validation first; Factory v1 fields plus lead_id, start_week, approval_id, price_cents, the world's product id |
| order status | read tool for status; delivery updates are recorded to the CRM |
| opt-out | written to the CRM's opt-out ledger and our own; holds on every channel |
| owner change | plain fields (a minimum price, a size rule) move our prices and are applied to the CRM |
| owner brief | policy pages read at session start and kept as business facts |

At startup `agent.log` shows `world tools: N listed, M mapped`, one line per need with the tool and its
fields, the tools not used, and `WORLD TOOL MISSING` for a required need with no tool.
`python -m operator_agent world-tools` prints the same for the current run.
