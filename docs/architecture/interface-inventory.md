---
type: architecture
status: proposed
confidence: unknown
---
# Interface inventory

A searchable list of edges between components; each edge should link to one [contract note](../contracts/README.md).

| Producer / owner | Consumer | Protocol / address | Payload/schema | Contract | Verified in |
|---|---|---|---|---|---|
| To discover | To discover | Unknown | Unknown | — | — |

Document the **real** URL, topic, route, WebSocket event or IPC channel when verified; also document how endpoints are discovered (env vars, service DNS, etc.). Never use assumed defaults as facts.

## Unverified interfaces

Track gaps here until they can be resolved through code, tests, or runtime inspection.
