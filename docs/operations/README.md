---
type: index
status: current
confidence: verified
updated: 2026-11-01
---
# Operations

Since 2026-11-01 the application runs as one root Compose project (`compose.yaml`, project `custodes`); see [ADR 0001](../decisions/0001-single-root-compose-project.md).

## Docker

- [Docker and runtime inventory](docker-runtime.md): Compose files, services, Dockerfiles, ports, volumes and persistence, the hub-state volume identity, data left at old paths, and the history of the per-folder layout
- [Docker Compose architecture](docker-compose-architecture.md): how `compose.yaml` and its overlays are structured
- [Dockerfiles](dockerfiles.md): each image in detail
- [Running CUSTODES](../running/README.md): which stack to start for which goal, one note per scenario with terminal commands (full stack, simulation, detector demo, dev overlay, isolated copy, hybrid native/Docker, Pi). [Startup scenarios](startup-scenarios.md) points there
- [Docker commands](docker-commands.md): command reference
- [Docker development](docker-development.md): dev overlay and rebuild loop
- Related architecture note: [Startup dependencies](../architecture/startup-dependencies.md)

## Native and testing

- [Local development (without Docker)](local-development.md): native runs from the new service folders, new venvs, the hub's legacy-state guard
- [Testing](testing.md): test paths, the 2026-11-01 results, safety boundaries
- [Development workflow](development-workflow.md): change path for code and docs

## Ground rules

- Commands in these notes match `compose.yaml` and `docker compose --help`. The results recorded in [Testing](testing.md) say exactly what was executed.
- Starting, stopping or rebuilding services needs authorization. Read-only checks (`docker compose config`, `docker image inspect`) do not.
- Never run `docker compose down -v`, `docker volume prune` or `docker system prune` against this host. They are **DESTRUCTIVE** and approval-only, and the hub state volume `camera-hub_hub-state` is shared with the old deployment.
- Do not read `.env` files or runtime data (hub `state/`, `video_source/`).
