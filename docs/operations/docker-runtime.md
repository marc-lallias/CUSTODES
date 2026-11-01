---
type: operations
status: current
confidence: verified
---
# Docker and runtime inventory

There is **no root-level Compose file**. Each service family has its own Compose project, so a full stack is several independent `docker compose` invocations. How they are meant to reach each other is described below; the canonical topology is not documented anywhere in the repo.

## Compose files

| Path | Services declared | Purpose | Evidence |
|---|---|---|---|
| `camera_service/service/docker-compose.yml` (project `camera-hub`) | `hub`, `pi-mock-1`, `pi-mock-2`, `consumer` (profile `demo`); volume `hub-state` | Hub plus two mock Pi nodes playing mp4 files | file |
| `dashboard_service/service/build/docker-compose.yml` | `web` (container `custo-web`) | Dashboard only; reaches the hub through `host.docker.internal` | file |
| `detector/detection-service/docker-compose.yml` | `detector`; `hub` + `dashboard` (profile `demo`, stand-ins); network `cameras` | Detector, optionally with a simulated hub and dashboard | file |
| `simulator/skysim/docker-compose.yml` | `skysim` | Simulated cameras + viewer | file |

## Dockerfiles

| Path | Builds service | Base / build context | Evidence |
|---|---|---|---|
| `camera_service/service/hub/Dockerfile` | Camera hub | python:3.12-slim-bookworm; context `./hub`; HEALTHCHECK `curl /api/health` | file |
| `camera_service/service/pi/Dockerfile` | Camera node | python:3.11-slim-bookworm; context `./pi`; arm64 + amd64 | file |
| `camera_service/service/consumer/Dockerfile` | Example consumer | python:3.12-slim-bookworm; context `./consumer`. **`COPY requirements.txt` but the folder has none** | file + listing |
| `dashboard_service/service/build/Dockerfile` | Dashboard | python:3.11-slim; context `build/` (see note) | file |
| `detector/detection-service/Dockerfile` | Detector | python:3.12-slim; targets `runtime` (default) and `demo`; build arg `TORCH` | file |
| `simulator/skysim/Dockerfile` | skysim | ubuntu:24.04 + Mesa EGL; HEALTHCHECK `/api/state` | file |

Dashboard note: the compose file and Dockerfile sit in `build/` with `build: .` and `COPY . .`, so the build context is `build/` itself. That folder holds only `Dockerfile`, `docker-compose.yml` and `videos/`. As written, `COPY requirements.txt .` would not find the app's `requirements.txt` or source. This is **inferred**; the build was not executed. They may have been moved there from the service root.

## Networks, ports and environment

| Service | Host ports → container | Network | Key env names |
|---|---|---|---|
| hub | 8080→8080, 8765→8765 | compose default | `CAMERAS_DIR`, `VIDEO_DIR`, `STATE_DIR`, `HTTP_PORT`, `WS_PORT`, `WS_PUBLIC_URL`, `JPEG_QUALITY`, `MAX_WIDTH`, `HTTP_THREADS`, `OSM_USER_AGENT`, `MAP_TILE_PROVIDER`, `LOG_LEVEL` |
| pi-mock-1 / pi-mock-2 | 8001→8000 / 8002→8000 | compose default | `CAMERA_ID`, `CAPTURE`, `FPS`, `QUALITY`, `MAX_WIDTH` |
| consumer | — | compose default | `HUB_URL=ws://hub:8765` |
| web (dashboard) | 5000→5000 | default + `extra_hosts: host.docker.internal:host-gateway` | `DASHBOARD_HOST`, `DASHBOARD_PORT`, `SECRET_KEY`, `VIDEO_FOLDER`, `HUB_WS_URL`, `HUB_HTTP_URL` |
| detector | none | `network_mode: host`; `extra_hosts` | `HUB_URL` (default `ws://127.0.0.1:8765`), `DASHBOARD_URL` (default `http://dashboard:5000`); `.env.example` gives `host.docker.internal` alternatives |
| detector demo `dashboard` | 5000→5000 | `cameras` | — |
| skysim | 6000-6003, 8090 | compose default | `LOG_LEVEL`, `LP_NUM_THREADS` (commented) |

Observations:
- The detector's `network_mode: host` plus its default `DASHBOARD_URL=http://dashboard:5000` cannot both apply: a service name does not resolve from the host network. Set `DASHBOARD_URL`, for example in `.env`; that file was not read.
- skysim's scene uses `ws://127.0.0.1:600x`. That only reaches skysim from a hub running on the host, not from a hub in its bridge network (**inferred**).
- Dashboard and detector demo stand-in both publish host port 5000, so they cannot run together on one host.

## Volumes and persistence

| Service | Mapping | Stateful? |
|---|---|---|
| hub | `./cameras:/data/cameras:ro` | no (input) |
| hub | named `hub-state:/data/state` | **yes**: `scenes.json`, `map/` (tile cache, rasters) |
| pi-mock-1/2 | `./cameras/source_mp4/camera_{2,3}.mp4:/data/mock.mp4:ro`, `./pi/pose_mock_{1,2}.json:/data/camera.json:ro` | no |
| consumer | `./captured:/captured` | yes (written frames) |
| web | `./videos:/app/videos:ro` | no |
| detector | `./config.yaml:/app/config.yaml:ro`, `./debug:/app/debug` | debug snapshots (yes, if enabled) |
| skysim | `./config:/app/config`, `./scenes:/app/scenes`, `./output:/app/output` | `output/` yes; config edits apply live |

Local runtime data that is gitignored and must not be scanned: `camera_service/service/hub/state/`, `dashboard_service/service/video_source/`, `detection_service/basemap_cache/`, `notebook/basemap_cache/`.

**Never move, rename, prune, mount over or delete a persistent volume** (in particular `hub-state`) during documentation or inventory work.

## Individual vs full-stack startup

Commands from the READMEs and compose comments. None of them were run during this documentation pass:

| Goal | Command (working dir) |
|---|---|
| Hub + 2 mock nodes | `docker compose up --build` (`camera_service/service/`) |
| … plus example consumer | `docker compose --profile demo up` (same) — see consumer Dockerfile issue |
| Hub without Docker | `hub/run.sh` |
| Dashboard | `docker compose up --build` (`dashboard_service/service/build/`), or `python app.py` (`dashboard_service/service/`) |
| Detector only | `docker compose up -d detector` (`detector/detection-service/`) |
| Detector with stand-ins | `docker compose --profile demo up` (same), then `http://localhost:5000` |
| Detector config check | `docker compose run --rm detector --check`; `python -m detector --config config.yaml --check` |
| After editing detector `config.yaml` | `docker compose up -d --force-recreate detector` |
| skysim | `docker compose up` (`simulator/skysim/`), viewer `http://localhost:8090` |

Proposals to unify startup belong in [Tasks](../tasks/README.md) (see [Backlog](../tasks/backlog.md)).
