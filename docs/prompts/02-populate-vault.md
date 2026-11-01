---
type: prompt
status: current
confidence: verified
---
# Prompt 02 — Populate Obsidian vault

```text
Read AGENTS.md and docs/00-home.md.

Your task is to populate the Obsidian vault at docs/ from EXISTING code
and configuration, not to redesign the application.

Discover logical services, exact source paths, startup configuration,
interfaces, consumers and producers, dependencies, persisted state/volume
mappings, and test locations. Exclude .venv, node_modules, .git,
.obsidian, generated outputs and runtime data as defined in AGENTS.md.
Do not read real secrets or .env files.

WRITE Markdown notes directly into docs/:
- one note per verified logical service, based on docs/services/_service-template.md;
- one contract note per verified external/cross-service interface;
- one flow note for each end-to-end behavior supported by code evidence;
- a verified system overview, component map, and interface inventory;
- relevant Docker/runtime and testing notes;
- updated registry tables and docs/00-home.md navigation as necessary.

Use YAML metadata, source-file evidence, and relative Markdown links with
.md extensions. Never invent URLs, names, ports or schemas. Mark uncertain
claims as unknown/inferred. Preserve useful existing documentation.

Only edit Markdown documentation under docs/. Do not edit application
source, Compose, Dockerfiles, credentials, test code, Git history, volumes,
or live services. Do not run destructive commands.

At the end, validate documentation links and report:
- files created/edited;
- verified service and interface counts;
- key architectural findings and source evidence;
- unresolved questions;
- any broken links or unverified statements.
```
