---
type: backlog
status: proposed
confidence: unknown
---
# Future automation ideas — Hermes and other agents

> **Brainstorm, not installed or authorized functionality.** Keep separate from verified operational docs.

## Task execution

- Queue human-authored tasks referencing service/contract/flow notes.
- Agent loads *only* task-specific documentation and code.
- Emit work log, changed-file list, test commands and results.
- Maintain auditable approvals and explicit identities.

## Git workflow

- Dedicated feature branches or worktrees for parallel agents.
- Never commit directly to the protected branch without review.
- Explicit confirmation for push, merge, force operations and branch deletion.

## Remote requests

- Future authenticated controller may accept remote work orders referring to vault task IDs.
- A Markdown file is **not** itself an access-control or remote-execution boundary.
- Require authentication, command allowlists, scoped credentials, path sandboxing, audit logs and approval gates.

## Test results

- Trigger only approved tests; capture stdout/stderr, duration, environment and exit status.
- Write a human-readable report back to the vault; preserve original raw logs outside tracked docs where appropriate.
- Identify hardware-dependent and destructive test suites.

## Preconditions

Verified service registry, stable contracts, permission model, isolated agent worktrees and recovery plans.
