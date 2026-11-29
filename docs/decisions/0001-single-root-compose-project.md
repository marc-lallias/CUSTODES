---
type: adr
status: current
confidence: verified
adr_id: "0001"
adr_status: accepted
date: 2026-11-01
---
# ADR 0001: One root Compose project with preserved names and volume identity

- **Status:** Accepted (2026-11-01)
- **Scope:** the Docker wiring of the whole repository (`compose.yaml`, `compose.dev.yaml`, `infra/compose.isolated.yaml`, `.env.example`)
- **Related:** [Docker and runtime](../operations/docker-runtime.md), [Docker Compose architecture](../operations/docker-compose-architecture.md), [Reorganization report](../architecture/reorganization-report.md)

## Context

Facts from before the 2026-11-01 reorganization. The removed files are still in git history.

- Four independent Compose projects, each started from its own folder with its own network:
  - `camera_service/service/docker-compose.yml`, project `camera-hub`: `hub`, `pi-mock-1/2`, `consumer`;
  - `dashboard_service/service/build/docker-compose.yml`: `web`;
  - `detector/detection-service/docker-compose.yml`, project `detection-service`: `detector` plus `demo` stand-ins;
  - `simulator/skysim/docker-compose.yml`, project `skysim`.
- No single command started the application. Services reached each other through host ports and `host.docker.internal`.
- Wiring problems in that layout:
  - The detector used `network_mode: host`, defaulting to `HUB_URL=ws://127.0.0.1:8765` and `DASHBOARD_URL=http://dashboard:5000`. A service name does not resolve on the host network.
  - The detector `demo` stand-ins sat on a network `cameras` that the host-network detector could not reach.
  - The demo stand-in and the real dashboard both bound host port 5000.
  - The consumer image could not be built (missing `requirements.txt`), and the dashboard build context `build/` did not contain the app.
- State that had to survive:
  - The volume `camera-hub_hub-state`, created by project `camera-hub`, holds the containerised hub's scenes and caches.
  - Two containers from the old layout were running: `skysim` and `detection-service-detector-1`.
  - The user had established container names (`camera-hub`, `pi-mock-1`, `pi-mock-2`, `camera-consumer`, `custo-web`, `skysim`) and image tags (`camera-node`, `custo-web`, `detector`, `skysim`).

## Decision

**Accepted:** the application is **one Compose project**, `custodes`, defined in the root `compose.yaml` and run from the repository root.

1. **One network, service-name addressing.** All services share the default network `custodes_default` and address each other by service name: `ws://hub:8765`, `http://dashboard:5000`, `ws://pi-mock-1:8000`, `ws://skysim:600x`.
   - The detector leaves the host network.
   - `dashboard` and `detector` declare `extra_hosts: host.docker.internal:host-gateway` for peers running natively on the host. Their URLs are overridable through `HUB_URL`, `DASHBOARD_URL`, `HUB_WS_URL` and `HUB_HTTP_URL`.
2. **Profiles instead of separate projects:**
   - default: `hub`, `pi-mock-1`, `pi-mock-2`, `dashboard`, `detector`;
   - `demo`: `consumer`;
   - `sim`: `skysim`;
   - `detector-demo`: `mock-hub`, `mock-dashboard`, `detector-demo`, with the stand-in dashboard on host port `${MOCK_DASHBOARD_PORT:-5001}`.
3. **Preserved container names and image tags.**
   - The names `camera-hub`, `pi-mock-1`, `pi-mock-2`, `camera-consumer`, `custo-web` and `skysim` stay. A second copy then fails with a name conflict instead of silently starting next to an old one.
   - The tags `camera-node`, `custo-web`, `detector` and `skysim` stay. New explicit tags: `camera-hub`, `hub-consumer`, `detector-demo`.
   - The dashboard service is renamed `web` → `dashboard`, because the detector addresses it by that name. Its container name `custo-web` stays.
4. **Preserved volume identity.** `volumes: hub-state: name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}`, so the new project mounts the **existing** hub state volume.
5. **Readiness by the applications.** `depends_on` uses only `condition: service_started`. Each client already reconnects with backoff ([Startup dependencies](../architecture/startup-dependencies.md)).
6. **Overlays instead of copies:**
   - `compose.dev.yaml` for development: the dashboard source mount and debug logging.
   - `infra/compose.isolated.yaml` for a throw-away copy next to a live deployment: no names, no host ports, `custodes-isolated/*` tags, tmpfs state.

## Alternatives considered

| Alternative | What it would have meant | Why not chosen |
|---|---|---|
| **Keep the per-service compose files** (possibly started together with several `-f` / `-p`) | No path or project changes; each team folder stays self-contained | Four networks remain, so cross-service addressing would keep going through host ports and `host.docker.internal`. The detector's unresolvable `dashboard` default and the unreachable demo profile would stay as they were. No single command would start the stack. The repository would still have four project names to stop and inspect |
| **Declare the volume `external: true`** | Compose would use `camera-hub_hub-state` without the project-label warning | On a fresh machine where that volume does not exist, `up` fails instead of creating it. The pinned `name:` reuses the volume when it exists and creates it when it does not. The cost is a **non-fatal** warning: `volume "camera-hub_hub-state" already exists but was created for project "camera-hub" (expected "custodes")`. A probe volume showed the data stays intact |
| **Keep `network_mode: host` for the detector** | The detector reaches a hub on `127.0.0.1:8765` without extra settings | Service names do not resolve on the host network, so the default `http://dashboard:5000` could not work and the detector could not join the project network or the demo stand-ins. The detector listens on nothing, so the host network gave it no inbound benefit. Native peers stay reachable through `host.docker.internal` (`extra_hosts`) |

## Consequences

Positive (verified 2026-11-01 unless stated):

- One command per goal from the repository root. See [Startup scenarios](../operations/startup-scenarios.md) and [Docker commands](../operations/docker-commands.md).
- `docker compose config -q` passes for every profile and both overlays.
- The isolated smoke test `tests/smoke/compose-smoke.sh` passed 27/27. It covered hub, nodes, dashboard, detector, consumer, skysim and the detector demo on the project network.
- Previously broken builds (consumer, dashboard) and the detector demo now work.
- The hub keeps its existing state, because the volume identity is preserved.

Costs and obligations:

- **Warning on every `up`** about the volume's project label, which is expected. If `HUB_STATE_VOLUME` changes, the hub starts on an empty state.
- **Shared, destructive surface.** `docker compose down -v` in the new project would delete the volume that the old project also used. It is **DESTRUCTIVE** and approval-only. Never recommend it, and never recommend `volume prune` or `system prune`.
- **Migration still pending:**
  - The two old containers (`skysim`, `detection-service-detector-1`) still run from the old projects and must be recreated from `compose.yaml` with owner approval.
  - Until then, two temporary symlinks keep their mount paths valid, and `--profile sim` conflicts with the old `skysim` on its name and ports.
  - See [Backlog](../tasks/backlog.md) B2.
- **Image tags are shared** with the old deployment, so a root build retags them. Use the isolated overlay for trial builds.
- **Fixed container names** mean one copy per host unless you use the isolated overlay. This is intentional.
- **Native peers need explicit URLs.** A hub or dashboard running on the host needs `HUB_URL=ws://host.docker.internal:8765` etc. and `--no-deps`.
- **skysim scene URLs.** `services/skysim/scenes/scene-1.json` still lists `ws://127.0.0.1:600x`. A hub inside the project must register skysim cameras as `ws://skysim:600x`. Since 2026-11-25 the shared `infra/cameras/skysim-scene.json` does this (see [skysim](../services/skysim.md)).
- **Testing:** the smoke test is the regression check for this decision. Real host-port runs with the real volume were not verified.

## Sources

- `compose.yaml` (header comment, `volumes:` comment, services `detector`, `dashboard`, `mock-*`), `compose.dev.yaml`, `infra/compose.isolated.yaml`, `.env.example` (`HUB_STATE_VOLUME` comment)
- Git history (`HEAD`): `camera_service/service/docker-compose.yml` (`name: camera-hub`), `detector/detection-service/docker-compose.yml` (`network_mode: host`, `networks: [cameras]`), `dashboard_service/service/build/docker-compose.yml`, `simulator/skysim/docker-compose.yml`
- Verification log of the reorganization, summarized in [Reorganization report](../architecture/reorganization-report.md) and [Testing](../operations/testing.md)
- The rationale for keeping container names and for not using `external: true` was recorded during the reorganization. The rationale for the other choices is taken from the wiring problems listed above.
