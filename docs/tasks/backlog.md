---
type: backlog
status: proposed
confidence: unknown
---
# Backlog

This list records **ideas**, not running automation or implemented features.

| Idea | Priority | Dependencies | Status |
|---|---|---|---|
| Document existing services and contracts | First | Read-only code audit | Done (initial pass; see [audit findings](documentation-audit-findings.md)) |
| Standardize Docker startup for individual and full stack | Later | Verified runtime inventory ([docker-runtime](../operations/docker-runtime.md)) and volume safeguards | Proposed |
| Resolve [audit findings](documentation-audit-findings.md) (broken consumer/dashboard builds, stale tests, unhandled detector events) | Next | Human decisions per item | Proposed |
| Create contract consistency checks | Later | Confirmed schemas and endpoint ownership | Proposed |
| Enable test result reporting from agents | Later | Safe test boundaries | Proposed |

See [Automation ideas](automation-ideas.md).
