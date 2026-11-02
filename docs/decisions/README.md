---
type: index
status: current
confidence: verified
updated: 2026-11-01
---
# Architecture decisions

Use short ADRs to record **why** a design choice was made, especially when the code does not make it obvious.

For a new decision, copy [_adr-template.md](_adr-template.md) to `NNNN-short-name.md` and register it below. Keep historical facts apart from new proposals, and do not invent rationales after the fact.

| ADR | Status | Date | Decision | Context |
|---|---|---|---|---|
| [0001](0001-single-root-compose-project.md) | Accepted | 2026-11-01 | One root Compose project (`custodes`, `compose.yaml`) with service-name networking, preserved container names and image tags, and the existing `camera-hub_hub-state` volume pinned by name | Replaces four per-folder Compose projects with broken cross-project wiring; see [Docker and runtime](../operations/docker-runtime.md) |
