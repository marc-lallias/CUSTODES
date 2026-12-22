---
type: operations
status: current
confidence: verified
updated: 2026-11-01
---
# Docker and runtime inventory

Since the 2026-11-01 reorganization, the whole application is **one Compose project**, `custodes`, defined in the root `compose.yaml`. All of its containers share one network, `custodes_default`, and reach each other by **service name** (`ws://hub:8765`, `http://dashboard:5000`, `ws://pi-mock-1:8000`, `ws://skysim:6000`). The rationale is in [ADR 0001](../decisions/0001-single-root-compose-project.md).

This note is the **short inventory**: files, ports, volumes and persistence. Details live in these notes:

| Topic | Note |
|---|---|
| How `compose.yaml` is structured (services, profiles, networking, env) | [Docker Compose architecture](docker-compose-architecture.md) |
| Each Dockerfile (stages, user, health check, `.dockerignore`) | [Dockerfiles](dockerfiles.md) |
| Which stack to start for which goal | [Startup scenarios](startup-scenarios.md) |
| Command reference | [Docker commands](docker-commands.md) |
| Dev overlay, live code, rebuild loop | [Docker development](docker-development.md) |
| Who waits for whom, and how reconnects work | [Startup dependencies](../architecture/startup-dependencies.md) |
| What moved where | [Reorganization report](../architecture/reorganization-report.md) |

Evidence: `compose.yaml`, `compose.dev.yaml`, `infra/compose.isolated.yaml`, `.env.example`, `services/*/Dockerfile`, `services/*/.dockerignore`. `docker compose config -q` was checked on 2026-11-01 for the default profile, `demo`, `sim`, `detector-demo`, `'*'`, the dev overlay and the isolated overlay. It resolved the project name `custodes`, the network `custodes_default` and the volume name `camera-hub_hub-state`.

## Compose files

| Path | Role | How to use it | Evidence |
|---|---|---|---|
| `compose.yaml` | The whole application: 10 services across four profiles (default, `demo`, `sim`, `detector-demo`), plus the named volume `hub-state` | `docker compose ...` from the repository root | file; `docker compose config` |
| `compose.dev.yaml` | Dev overlay. Mounts the dashboard source `./services/dashboard:/app` with `PYTHONDONTWRITEBYTECODE=1`, sets hub and skysim to `LOG_LEVEL: DEBUG`, and has a commented geometry-library mount for the hub. Nothing reloads by itself: restart the service after you edit code | `docker compose -f compose.yaml -f compose.dev.yaml up --build` | file; verified in isolation (source mount live, `GET /` 200) |
| `infra/compose.isolated.yaml` | Throw-away copy next to a live deployment. It applies `!reset` to `container_name` and `ports`, tags images `custodes-isolated/*`, uses tmpfs for `/data/state`, `/app/debug`, `/app/output` and `/captured`, mounts the skysim config and scenes read-only, and renames `hub-state` to `custodes-isolated_hub-state` (not mounted) | `docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated ...` | file; `docker compose config -q` |
| `.env.example` | Every variable is optional: `HUB_URL`, `DASHBOARD_URL`, `TORCH`, `HUB_WS_URL`, `HUB_HTTP_URL`, `DASHBOARD_SECRET_KEY`, `WS_PUBLIC_URL`, `OSM_USER_AGENT`, `MAP_TILE_PROVIDER`, `HUB_STATE_VOLUME`, `MOCK_DASHBOARD_PORT`, `HUB_SCENE`, `SKYSIM_SCENARIO`, `SKYSIM_MODE`, `SKYSIM_SCENE`, `LP_NUM_THREADS` | copy it to `.env` next to `compose.yaml`; `.env` is git-ignored and was not read | file |

Paths in the overlays resolve against the repository root, the folder of the first `-f` file.

## Services

| Service | Profile | Build (context / target) | Image | `container_name` | restart |
|---|---|---|---|---|---|
| `hub` | default | `./services/camera-hub` | `camera-hub:latest` | `camera-hub` | unless-stopped |
| `pi-mock-1`, `pi-mock-2` | default | `./services/camera-node` | `camera-node:latest` | `pi-mock-1`, `pi-mock-2` | unless-stopped |
| `dashboard` | default | `./services/dashboard` | `custo-web:latest` | `custo-web` | unless-stopped |
| `detector` | default | `./services/detector`, target `runtime`, arg `TORCH=${TORCH:-none}` | `detector:latest` | — (generated) | unless-stopped |
| `consumer` | `demo` | `./services/hub-consumer` | `hub-consumer:latest` | `camera-consumer` | unless-stopped |
| `skysim` | `sim` | `./services/skysim` | `skysim:latest` | `skysim` | unless-stopped |
| `mock-hub`, `mock-dashboard` | `detector-demo` | `./services/detector`, target `demo` | `detector-demo:latest` | — | none |
| `detector-demo` | `detector-demo` | `./services/detector`, target `runtime` (no `TORCH` arg) | `detector:latest` | — | none |

`depends_on` only uses `condition: service_started`: `dashboard`, `detector` and `consumer` depend on `hub`, and `detector-demo` depends on `mock-hub` and `mock-dashboard`. Readiness comes from each application's own reconnect loop. See [Startup dependencies](../architecture/startup-dependencies.md).

## Dockerfiles

| Path | Base | Stages / entry | Health check | Notes |
|---|---|---|---|---|
| `services/camera-hub/Dockerfile` | `python:3.12-slim-bookworm` | `CMD python app.py`; `EXPOSE 8080 8765` | `curl -fsS http://localhost:8080/api/health` (30 s / 5 s / start 30 s / 3 retries) | `.dockerignore` excludes `state/` and `tests/` (the old image had local state baked in) |
| `services/camera-node/Dockerfile` | `python:3.11-slim-bookworm` | `CMD python pi_camera_node.py`; `EXPOSE 8000` | — | also built by `build_pi.sh` (this machine's architecture) and `build_for_pi.sh` (arm64, loaded on the Pi over ssh) |
| `services/dashboard/Dockerfile` | `python:3.11-slim` | `CMD python app.py`; `EXPOSE 5000` | — | moved from `build/Dockerfile` to the service root, so the context now contains the app; `.dockerignore` excludes `video_source/`, `videos/` |
| `services/detector/Dockerfile` | `python:3.12-slim` | stages `runtime` and `demo` (adds `tools/`); last stage `FROM runtime` (the default); `ENTRYPOINT python -m detector`, `CMD --config /app/config.yaml`; `USER detector` (uid 10001); `ARG TORCH=none\|cpu\|cuda` | — | listens on nothing |
| `services/hub-consumer/Dockerfile` | `python:3.12-slim-bookworm` | `CMD python consumer.py --all` | — | `requirements.txt` (`websockets==17.0.1`) is new. The image could not be built before |
| `services/skysim/Dockerfile` | `ubuntu:24.04` (+ Mesa EGL) | `CMD python -m skysim --config /app/config/sim_config.yaml`; `EXPOSE 6000-6003 8090` | Python `urllib` GET `http://127.0.0.1:8090/api/state` (30 s / 5 s / start 90 s) | — |

All seven images were built on 2026-11-01 under `custodes-isolated/*`. Five of them existed before the move (`camera-hub-hub`, `camera-node`, `custo-web`, `detector`, `skysim`). For those five, Entrypoint, Cmd, WorkingDir, User, ExposedPorts and Healthcheck are identical to the old images. Full comparison: [Dockerfiles](dockerfiles.md).

## Ports (host to container)

| Host port | Container port | Service | Profile | Notes |
|---|---|---|---|---|
| 8080 | 8080 | `hub` | default | console + REST ([hub REST API](../contracts/hub-rest-api.md)) |
| 8765 | 8765 | `hub` | default | WebSocket API ([hub WebSocket API](../contracts/hub-websocket-api.md)) |
| 8001 | 8000 | `pi-mock-1` | default | camera-node WebSocket |
| 8002 | 8000 | `pi-mock-2` | default | camera-node WebSocket |
| 5000 | 5000 | `dashboard` | default | web UI + Socket.IO |
| 6000–6003 | 6000–6003 | `skysim` | `sim` | one camera WebSocket per scene camera. **The old `skysim` container holds these host ports today** |
| 8090 | 8090 | `skysim` | `sim` | ground-truth viewer. Same caveat |
| `${MOCK_DASHBOARD_PORT:-5001}` | 5000 | `mock-dashboard` | `detector-demo` | 5001 so it does not clash with the real dashboard on 5000 |
| — | — | `detector`, `detector-demo`, `consumer`, `mock-hub` | — | no published ports. `mock-hub` serves 8765 inside the network only |

With `infra/compose.isolated.yaml` no host port is published. Reach those services with `docker compose ... exec`.

## Volumes and persistence

| Service | Source | Target | Mode | Persistent / stateful? | Isolated overlay |
|---|---|---|---|---|---|
| `hub` | `./infra/cameras` | `/data/cameras` | ro | input (descriptor `cameras.json` + `source_mp4/camera_0..3.mp4`) | same |
| `hub` | **named volume `hub-state` → `camera-hub_hub-state`** | `/data/state` | rw | **YES**: `scenes.json`, map tile cache, rasters | tmpfs |
| `pi-mock-1` / `pi-mock-2` | `./infra/cameras/source_mp4/camera_2.mp4` / `camera_3.mp4` | `/data/mock.mp4` | ro (file) | input | same |
| `pi-mock-1` / `pi-mock-2` | `./services/camera-node/pose_mock_1.json` / `pose_mock_2.json` | `/data/camera.json` | ro (file) | input; edits apply while running | same |
| `dashboard` | `./services/dashboard/videos` | `/app/videos` | ro | input (folder currently empty) | same |
| `dashboard` (dev overlay only) | `./services/dashboard` | `/app` | rw | source tree | — |
| `detector`, `detector-demo` | `./services/detector/config.yaml` | `/app/config.yaml` | ro (file) | read **once** at start | same |
| `detector` | `./services/detector/debug` | `/app/debug` | rw | yes: snapshots while `debug.enabled: true` (the committed value) | tmpfs |
| `consumer` | `./services/hub-consumer/captured` | `/captured` | rw | yes: written frames | tmpfs |
| `skysim` | `./services/skysim/config` | `/app/config` | rw | config and scenarios; `image`/`objects` edits apply live | ro |
| `skysim` | `./services/skysim/scenes` | `/app/scenes` | rw | scene files | ro |
| `skysim` | `./infra/cameras` | `/data/cameras` | ro | shared scene `skysim-scene.json` | ro |
| `skysim` | `./services/skysim/output` | `/app/output` | rw | yes: videos of recorded scenarios, truth log, probe output | tmpfs |

Every bind-mount source exists. Single-file mounts point at files, not directories (checked by `tests/smoke/compose-smoke.sh`).

### Hub state volume identity

- The volume `camera-hub_hub-state` already exists. The old project `camera-hub` created it (label `com.docker.compose.project=camera-hub`), and it holds the containerised hub's scenes and caches. Its contents were **not** read or mounted during the reorganization.
- `compose.yaml` pins the name `volumes: hub-state: name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}`, so the `custodes` project reuses **the same volume** and does not start on an empty one.
- Compose prints a **non-fatal** warning for this: `volume "camera-hub_hub-state" already exists but was created for project "camera-hub" (expected "custodes")`. A probe volume confirmed that the data stays intact. `external: true` was not used, because then `up` fails on a fresh machine where the volume does not exist yet ([ADR 0001](../decisions/0001-single-root-compose-project.md)).
- If you change `HUB_STATE_VOLUME`, the hub starts on an **empty** state.
- **Never** run `docker compose down -v`, `docker volume rm`, `docker volume prune` or `docker system prune --volumes` against this host. They are **DESTRUCTIVE**: they delete the hub state shared by the old and new projects. Run them only with explicit owner approval.

### Data left at the old paths (untracked, deliberately not moved)

Compose does not use any of this. Only **native** runs need it.

| Old path | What | Used by | Move (owner approval required) |
|---|---|---|---|
| `camera_service/service/hub/state/` (32 MB) | `scenes.json` + map tile cache of the **native** hub | `services/camera-hub/run.sh`, which refuses to start while `./state` is missing and this folder exists | `mv camera_service/service/hub/state services/camera-hub/state` |
| `dashboard_service/service/video_source/` (39 MB) | clips for the native dashboard (`VIDEO_FOLDER` default `video_source`, relative to the working directory) | `python app.py` in `services/dashboard/` | `mv dashboard_service/service/video_source services/dashboard/video_source` |
| `camera_service/.venv`, `detector/.venv`, `detection_service/.venv`, `dashboard_service/.venv`, `dashboard_service/service/.venv`, `camera_service/service/yolo-viewer/.venv` | Python venvs, which cannot be relocated | nothing new. Create fresh venvs in the new folders ([Local development](local-development.md)) | delete only after review |
| `detection_service/basemap_cache`, `notebook/basemap_cache`, `detection_service/pics`, `notebook/step*.png`, `__pycache__/` | caches and pictures from the research code | research notebooks (unverified) | — |

### Old containers still running and temporary symlinks

- Two containers from the old layout are still running, untouched: `skysim` (project `skysim`) and `detection-service-detector-1` (project `detection-service`, `network_mode: host`). On 2026-11-01 their bind mounts still pointed at `simulator/skysim/...` and `detector/detection-service/...`.
- The trees were renamed as whole directories, so the inodes stayed the same and the running containers keep working. Two **temporary, untracked symlinks** keep the old paths valid in case Docker restarts the containers (`restart: unless-stopped`):
  - `detector/detection-service -> ../services/detector`
  - `simulator/skysim -> ../services/skysim`
- Remove the symlinks only after both containers have been recreated from `compose.yaml`. Stopping them needs owner approval. The proposed steps are in the [Backlog](../tasks/backlog.md).
- While the old `skysim` container runs, `docker compose --profile sim up` in the root project fails on the name conflict (`container_name: skysim`) and on host ports 6000–6003/8090. This conflict is intentional: a second copy cannot start silently.

### Images shared with the old deployment

`compose.yaml` keeps the tags `camera-node`, `custo-web`, `detector` and `skysim` `:latest` that the old projects used, and adds `camera-hub`, `hub-consumer` and `detector-demo`. Building the root project **retags** those shared tags. Running containers keep the image they were created from. *Inferred (standard Docker behaviour, not tested here):* if the old projects are recreated after a root build, they get the new image. To build without touching these tags, use `infra/compose.isolated.yaml`.

`detector` and `detector-demo` both use the tag `detector:latest`. Only `detector` passes `TORCH`, so a `detector-demo` build replaces a torch-enabled `detector:latest` with a NumPy-only one (inferred, not tested). See the [audit findings](../tasks/documentation-audit-findings.md).

## Safety rules

- Use `docker compose config` and `docker image inspect` for read-only checks. `up`, `down`, `stop`, `restart`, `run` and `build` change runtime state and need authorization.
- Do not stop, recreate or remove `skysim` or `detection-service-detector-1` without the owner's approval.
- Do not mount, copy, move or prune `camera-hub_hub-state`. Do not read the legacy `state/` or `video_source/` folders.
- For trials next to the live containers, use `infra/compose.isolated.yaml` (`tests/smoke/compose-smoke.sh` does).

## History: the per-folder layout (before 2026-11-01)

Before the reorganization there was no root Compose file. Four independent projects, each with its own network, were started from their own folders:

| Removed file (still in git history) | Project | Services |
|---|---|---|
| `camera_service/service/docker-compose.yml` | `camera-hub` (`name:` set) | `hub`, `pi-mock-1`, `pi-mock-2`, `consumer` (profile `demo`); volume `hub-state` |
| `dashboard_service/service/build/docker-compose.yml` | unnamed (Compose derives `build` from the folder; inferred) | `web` (container `custo-web`), hub reached through `host.docker.internal` |
| `detector/detection-service/docker-compose.yml` (+ `.env.example`) | `detection-service` | `detector` (`network_mode: host`), stand-ins `hub` + `dashboard` (profile `demo`, network `cameras`) |
| `simulator/skysim/docker-compose.yml` | `skysim` | `skysim` |

Problems in that layout, all fixed by the reorganization:

- the consumer image could not be built (no `requirements.txt`);
- the dashboard's build context `build/` did not contain the app;
- on the host network, the detector could not resolve `http://dashboard:5000`;
- the detector demo stand-ins were unreachable from the host-network detector;
- both the demo stand-in and the real dashboard bound host port 5000.

The new environment variables are in `.env.example` at the root. See [audit findings](../tasks/documentation-audit-findings.md) items 1, 2, 7, 13.

## Unverified

- The real stack on host ports with the real `camera-hub_hub-state` volume. It was not started, to avoid writing persistent data and clashing with the live `skysim`.
- `TORCH=cpu|cuda` builds and the commented GPU `deploy:` block.
- Deployment to a real Raspberry Pi (`services/camera-node/build_for_pi.sh`).
