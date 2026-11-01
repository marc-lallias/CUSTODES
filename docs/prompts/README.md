---
type: index
status: current
confidence: verified
---
# Reusable agent prompts

**Recommended first action:** run [Prompt 01 — Populate vault](01-populate-vault.md). It inspects the repository **and writes Markdown notes directly into `docs/`**, leaving application code untouched.

- [00 — Optional read-only audit](00-optional-read-only-audit.md): only if you want to preview findings before authorizing any documentation edits. **This does not create Obsidian notes.**
- [01 — Populate vault](01-populate-vault.md): discover the system and **create/edit `docs/**/*.md`**.
- [02 — Verify and enrich vault](02-verify-and-enrich-vault.md): validate and improve existing Obsidian documentation against code evidence.
- [03 — Maintain after change](03-maintain-after-change.md): use after explicitly authorized source modifications.

Copy the prompt text into a terminal coding agent at the repository root. These Markdown files are reusable instructions, not executable scripts.

The phrase **do not edit application files** is compatible with **write vault documentation**. Never say simply "do not edit any files" to an agent you expect to document the system.
