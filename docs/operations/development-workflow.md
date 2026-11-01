---
type: operations
status: proposed
confidence: unknown
---
# Development workflow

## Change path

1. Identify requested behavior and its [flow](../flows/README.md).
2. Read only affected [services](../services/README.md) and [contracts](../contracts/README.md).
3. Verify implementation and choose small changes.
4. Check consumer impact and update schemas if required.
5. Run targeted tests when authorized.
6. Update affected documentation; log unknowns and skipped checks.
7. Review diff before commit.

## Future Git automation

Branches or worktrees per task, human review, protected mainline, and explicit commit permissions are planned ideas; see [Automation ideas](../tasks/automation-ideas.md). No autonomous Git execution is configured by this starter.
