---
type: prompt
status: current
confidence: verified
---
# Prompt 03 — Maintain docs after an authorized feature change

```text
Read AGENTS.md and docs/00-home.md.

The user has authorized a specific feature change separately. Identify its
relevant flow, services, contracts, and tests through the vault. Verify actual
implementation. Make only the authorized changes, preserve compatibility
unless explicitly instructed otherwise, and run appropriate permitted tests.

Update impacted Markdown notes under docs/ so they reflect implemented
behavior. Keep proposals in docs/tasks/. Verify all relative links and
source references. Report which tests were actually run and which were not.

Do not commit, push, deploy, restart production services, or modify
persistent volumes without the user's explicit permission.
```
