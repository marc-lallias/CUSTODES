---
type: prompt
status: current
confidence: verified
---
# Optional prompt 00 — Read-only repository audit

```text
Read AGENTS.md and docs/00-home.md.

Perform a READ-ONLY audit of this existing working repository.
Discover logical services independently of folder names; locate their real
source paths, startup commands, Dockerfiles and Compose files, exposed
interfaces, dependencies, volume mappings and relevant tests.

Inspect only relevant code, configuration, manifests and tests. Obey ALL
exclusion/secret rules in AGENTS.md. Do not recurse into installed dependencies,
virtual environments, generated files, or runtime volumes. Do not read .env.

Return:
1. Concise service inventory with evidence file paths.
2. Verified cross-service connections and protocol details.
3. Interface/contract candidates with code evidence.
4. Runtime/Docker/test inventory at a high level.
5. Unknowns and questions requiring confirmation.

Do not create or edit files, run containers, modify Git, or restart services.
Do not invent paths, endpoints, or messages.
```
