# Unclassified runs

Runs whose world could not be identified from their own `start_session` line. They are kept
here on purpose: a run is never filed under
[`../market-week/traces/simhours/`](../market-week/traces/simhours/) on a guess.

| Session id | Date | Agent version | Why it is here |
|---|---|---|---|
| `check-run_id` | 2026-12-25 | unknown | `world.mcp_url` is the literal placeholder `check-mcp_url`, with no `inbound_url`. It is neither a Sim Hours host nor a local address. |

`check-run_id` looks like a contract self-check rather than a session against any world:
every field carries a placeholder (`check-text`, `check-brief`, `check-client_name`,
`check-kind`, `check-stop_id`), and its one world call failed with
`ValueError: unknown url type: 'check-mcp_url'`. It is not evidence of a run against Sim
Hours or against the local test bed, and it carries no score.
