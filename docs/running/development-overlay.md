---
type: runbook
status: current
confidence: inferred
---
# Scenario: development overlay

`compose.dev.yaml` on top of `compose.yaml`. It mounts the dashboard source live (`./services/dashboard:/app`, with `PYTHONDONTWRITEBYTECODE=1`) and sets the hub and skysim to `LOG_LEVEL: DEBUG`. A commented-out mount for the project geometry library (`./research/detection_service/src:/app/src:ro`) on the hub can be enabled there.

## Start

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose -f compose.yaml -f compose.dev.yaml --profile sim up -d --build hub dashboard detector skysim   # with the simulation
```

## After editing code

Nothing reloads by itself:

```bash
docker compose -f compose.yaml -f compose.dev.yaml restart dashboard     # dashboard: source is mounted, restart is enough
docker compose -f compose.yaml -f compose.dev.yaml up -d --build hub     # other services: code is in the image, rebuild
```

Keep passing both `-f` files on every command for this stack. Otherwise Compose recreates the services without the overlay.

## Verification

- `docker compose config` OK. In an isolated run the dashboard source mount was live and `GET /` returned 200 ([Docker Compose architecture](../operations/docker-compose-architecture.md)).

Related: [Running index](README.md) · [Development workflow](../operations/development-workflow.md)
