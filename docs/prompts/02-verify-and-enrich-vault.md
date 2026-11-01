---
type: prompt
status: current
confidence: verified
---
# Prompt 02 — Verify and enrich the populated vault

```text
Read AGENTS.md and docs/00-home.md.

The Obsidian vault already contains some project documentation under docs/.
Your task is to verify it against the ACTUAL code and configuration,
fix inaccurate or broken documentation, and fill material gaps.

- Explore only relevant source, config, and tests. Follow exclusion and
  secret rules in AGENTS.md (including .venv and runtime volume data).
- Check service notes, contracts, flow diagrams, runtime/test notes,
  evidence paths, and all relative Markdown links.
- Correct notes proven inaccurate by code or config. Do not fabricate
  interfaces, paths, or success results.
- Create missing docs/**/*.md notes when there is code evidence.
- Update docs/00-home.md and relevant registries to link new notes.
- Use YAML metadata and relative Markdown links ending in .md.
- Keep plans in docs/tasks/ clearly marked proposed.

You MUST write any verified corrections into the Obsidian vault at docs/;
do not merely describe changes to make.

Permission: edit Markdown files under docs/ only. Do NOT change source,
tests, Dockerfiles, Compose, Git history, secrets, or runtime data.
Do not run services or destructive commands.

Report the notes you edited, verified findings, unresolved gaps,
and validation results for note links and referenced source paths.
```
