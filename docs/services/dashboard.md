---
type: service
status: current
confidence: verified
service_id: dashboard
compose_service: dashboard
container_name: custo-web
image: custo-web:latest
source: services/dashboard/
updated: 2026-11-01
---
# Service: Dashboard ("Scene Inspector")

> Source lives in `services/dashboard/` since the 2026-11-01 reorganization (was `dashboard_service/service/`). It runs from the root `compose.yaml` as service **`dashboard`** (renamed from `web`; the container is still called `custo-web`). Background: [Reorganization report](../architecture/reorganization-report.md), [ADR 0001](../decisions/0001-single-root-compose-project.md).

## Purpose

A web map of the scene. It is a Flask + Flask-SocketIO server that turns scene and camera geometry into deck.gl `LayerSpec`s and pushes them live to browsers. It imports scenes and poses from the [camera hub](camera-hub.md), proxies the hub's camera streams, and draws the live detection voxels sent by the [detector](detector.md).

It does **not** own scenes (the hub does) and does not detect anything.

## Internal architecture

All paths are relative to `services/dashboard/`.

| Part          | Files / symbols                                                                                              | Role                                                                    |
| ------------- | ------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| App wiring    | `app.py` — `create_app()`, `hub_fingerprint()`, `__main__` → `socketio.run(..., allow_unsafe_werkzeug=True)` | HTTP routes, `default_load/` auto-load, `HubClient` start               |
| Config        | `config.py` — class `Config`                                                                                 | Every setting comes from an env var (see below)                         |
| Real-time     | `socket_events.py` — `register_socket_events`, `publish_scene`                                               | Socket.IO handlers (browser and voxel producers)                        |
| Hub link      | `hub_client.py` — `HubClient` (daemon thread, asyncio, fixed-delay reconnect)                                | WebSocket client of the hub (`list`, `registry_event`)                  |
| Hub import    | `hub_source.py` — `HubImport`, `HubSceneSource`                                                              | Hub shapes → `JsonSceneSource`                                          |
| Map state     | `dashboard.py`, `models.py`, `py_deck_map.py`                                                                | Scene state and LayerSpec building                                      |
| Voxels        | `voxel_store.py` (`VoxelStore`, web-server singleton), `voxel_grid.py` (`CELL_M = 10.0`)                     | Live detection voxel layer, stale cubes reset after `VOXEL_RESET_AFTER` |
| Geometry      | `frustum_overlap.py`, `scene_source.py` (`DemoSceneSource`), `scene_json_source.py` (`JsonSceneSource`)      | Frustums, camera-overlap cubes, scene sources                           |
| Extras        | `geoserver_client.py`, `realtime.py` (`SpherePusher` demo), `video_library.py` (`VideoLibrary`)              | WMS overlay, push demo, per-camera clips                                |
| Test producer | `send_voxels.py`                                                                                             | Manual Socket.IO producer of `voxel_update`                             |
| Front end     | `templates/index.html`, `static/js/dashboard.js`, `static/js/deck_layers.js`, `static/css/dashboard.css`     | Browser UI (MapLibre + deck.gl)                                         |
| Startup data  | `default_load/scene.json`, `default_load/cameras.json`                                                       | Loaded at startup when present                                          |

Scene sources, in the order they win (docstring of `app.py`): `default_load/` at startup, then the live hub import (started last, so it replaces the files), then manual picks in the sidebar.

## Entry points

| Mode | Command | Working directory |
|---|---|---|
| Container | Image `CMD ["python", "app.py"]`; `compose.yaml` repeats `command: ["python", "app.py"]` | `/app` (image `WORKDIR`) |
| Native | `python app.py` | `services/dashboard/` (required: `default_load` and `VIDEO_FOLDER` are resolved against the current directory) |

## Dependencies

- **Other services:** the [camera hub](camera-hub.md) (optional at runtime). The dashboard starts and serves the map without it. `HubClient` retries every `HUB_RECONNECT_S` (default 5 s), and `GET /api/hub` reports `connected` and `last_error` (`hub_client.py`, `app.py:api_hub`). `HUB_ENABLED=0` switches the link off. In compose, `depends_on: hub: condition: service_started` only orders the start; it does not wait for readiness. See [Startup dependencies](../architecture/startup-dependencies.md).
- **Inbound producers:** the [detector](detector.md) (and `send_voxels.py`) connect to it. The dashboard never connects to the detector.
- **Python:** `requirements.txt`: `Flask>=3.0,<4`, `Flask-SocketIO>=5.3,<6`, `simple-websocket>=1.0`, `websockets>=10.4` (without it the hub import is skipped and the log says so, `hub_client.py`), `pydeck>=0.8`, `numpy>=1.21`. `python-socketio[client]` is only needed by `test/manual_push_test.py`.

## Contracts

| Direction | Other side | Contract | Evidence |
|---|---|---|---|
| Out (WS client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md) (`list` + `registry_event` only, no frames) | `hub_client.py` |
| Out (HTTP proxy) | Hub REST | [Hub REST API](../contracts/hub-rest-api.md) `stream.mjpg`, `snapshot.jpg` | `app.py:_proxy_hub` |
| In (Socket.IO) | [Detector](detector.md), `send_voxels.py` | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `socket_events.py` |
| In/out (Socket.IO) | Browser | [Dashboard browser Socket.IO](../contracts/dashboard-browser-socketio.md) | `socket_events.py`, `static/js/dashboard.js` |
| In (HTTP) | Browser | [Dashboard HTTP API](../contracts/dashboard-http-api.md) | `app.py` |
| In (files) | Operators | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) via `default_load/` | `app.py`, `default_load/*.json` |

Flows: [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md), [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md), [Camera pose update](../flows/camera-pose-update.md).

## Environment variables

All of them are read in `config.py` (`Config`). The table shows the code default (native run) and what `compose.yaml` sets (resolved with `docker compose config`, no `.env` present).

| Variable | Code default | `compose.yaml` | Notes |
|---|---|---|---|
| `DASHBOARD_HOST` | `0.0.0.0` | `0.0.0.0` | Also set as image `ENV` |
| `DASHBOARD_PORT` | `5000` | `5000` | Also set as image `ENV` |
| `SECRET_KEY` | `dev-secret-change-me` | `${DASHBOARD_SECRET_KEY:-change-me}` | Compose reads **`DASHBOARD_SECRET_KEY`** from `.env` and passes it as `SECRET_KEY` |
| `HUB_ENABLED` | `1` (`0`, `false`, `no` or empty switch it off) | not set (commented `# HUB_ENABLED: 0`) | |
| `HUB_WS_URL` | `ws://localhost:8765` | `${HUB_WS_URL:-ws://hub:8765}` | Address of the hub **as seen from the dashboard process** |
| `HUB_HTTP_URL` | `http://localhost:8080` | `${HUB_HTTP_URL:-http://hub:8080}` | Used for the MJPEG/snapshot proxy |
| `HUB_RECONNECT_S` | `5` | not set | Minimum 0.5 s (`HubClient.__init__`) |
| `HUB_SCENE` | empty (all scenes) | `${HUB_SCENE:-}` | Hub scene id or name put on the map at startup, as if picked, until someone picks in the UI (`HubImport.preferred`, `hub_source.py`). The live voxels are placed in the box of the scene on the map, so it must be the scene the detector sends. Added 2026-11-25 |
| `HUB_STREAM_TIMEOUT_S` | `20` | not set | Proxy socket timeout, doubles as stall detector |
| `VIDEO_FOLDER` | `video_source` (relative to the current directory, `video_library.py` uses `os.path.abspath`) | `/app/videos` | See "Volumes" |
| `GEOSERVER_WMS_URL` | `https://ahocevar.com/geoserver/wms` | not set | Public demo GeoServer, used by the browser |
| `GEOSERVER_WMS_LAYERS` | `topp:states` | not set | |
| `TERRAIN_DEM_URL` | `https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png` | not set | AWS terrarium DEM, used by the browser |
| `SATELLITE_TILE_URL` / `SATELLITE_ATTRIBUTION` | Esri World Imagery `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}` / Esri credit | not set | XYZ raster tiles for the sidebar toggle **Satellite ground** (Environment panel, off by default; added 2026-12-20). Sent to the browser as `config.satellite`; drawn by `setSatellite` in `static/js/dashboard.js` under the hillshade, the GeoServer overlay and the base map's labels |
| `SPHERE_HZ` | `10` | not set | `SpherePusher` demo rate |
| `VOXEL_CELL_M` | `10.0` | not set | Must match the detector output's `cell_m` |
| `VOXEL_RESET_AFTER` | `3.0` | not set | 0 = keep voxels |
| `VOXEL_ICON_ZOOM` / `VOXEL_ICON_MAX` / `VOXEL_ICON_CLUSTER_M` | `14` / `400` / `150` | not set | Detection icons (added 2026-11-25): below this MapLibre zoom and with at most this many voxels, the browser draws one fixed-size icon per group of voxels closer than `VOXEL_ICON_CLUSTER_M` metres, with the voxel count. Sent to the browser as `config.voxelIcons`; the sidebar toggle "Icons when zoomed out" switches it per viewer (localStorage). Client-side only: `voxelIconSpecs`/`clusterVoxels` in `static/js/dashboard.js` |
| `OVERLAP_MIN_COUNT` / `OVERLAP_MAX_COUNT` / `OVERLAP_MAX_CUBES` | `2` / `4` / `60000` | not set | |
| `CAMERA_DOME_M` | `18` | not set | |
| `PYTHONDONTWRITEBYTECODE` | — | `1` in `compose.dev.yaml` only | No root-owned `__pycache__` in the mounted tree |

Root `.env.example` documents `HUB_WS_URL`, `HUB_HTTP_URL` and `DASHBOARD_SECRET_KEY` for this service; all are optional.

## Ports

| Port | Where | Evidence |
|---|---|---|
| 5000/tcp | Container listens (`DASHBOARD_PORT`), image `EXPOSE 5000`; compose publishes `5000:5000` | `Dockerfile`, `compose.yaml` |

The detector-demo stand-in dashboard uses host port 5001 so it does not clash with this one (see [Detector](detector.md)).

## Network and DNS

- Network: the project default network `custodes_default` (project name `custodes`).
- Other containers reach it as **`http://dashboard:5000`** (service name). That is why the compose service was renamed from `web` to `dashboard`: the detector addresses it by that name.
- It reaches the hub as `ws://hub:8765` / `http://hub:8080`. Before the reorganization it used `host.docker.internal`.
- `extra_hosts: host.docker.internal:host-gateway` is declared for a hub that runs natively on the Docker host. In that case set `HUB_WS_URL=ws://host.docker.internal:8765` and `HUB_HTTP_URL=http://host.docker.internal:8080` in `.env`, and start with `--no-deps`.
- Browsers only talk to the dashboard. Camera streams reach them through the dashboard's proxy (`/api/cameras/<uid>/stream.mjpg`, `snapshot.jpg`), so the browser does not need to reach the hub directly.

## Volumes and bind mounts

| Mount | Mode | Purpose |
|---|---|---|
| `./services/dashboard/videos` → `/app/videos` | read-only | Optional per-camera clips (`VIDEO_FOLDER=/app/videos`). The folder exists, is empty, is git-ignored (`.gitignore`: `services/dashboard/videos/`) and is excluded from the image (`.dockerignore`) |
| `./services/dashboard` → `/app` | read-write | **`compose.dev.yaml` only**: live source tree replaces the copy in the image. There is no reloader: restart the service after edits |

No named volume, no persistent state. The isolated overlay (`infra/compose.isolated.yaml`) only drops `container_name` and `ports` for this service and retags the image `custodes-isolated/custo-web:latest`.

**Native run, clips left at the old path.** The clips of the natively run dashboard are still in `dashboard_service/service/video_source/` (one `camera_1.mp4`, about 39 MB, untracked). They were deliberately not moved. A native run from `services/dashboard/` therefore finds no `video_source/` folder. Two ways to fix it:

- Move the folder. This needs the owner's approval: `mv dashboard_service/service/video_source services/dashboard/video_source`.
- Or point at the old folder for one run: `VIDEO_FOLDER=../../dashboard_service/service/video_source python app.py`. This should work because the path is resolved against the current directory, but it was not run.

## External hardware and software

- **No special hardware.**
- **Browser CDNs** (`templates/index.html`): `https://unpkg.com/maplibre-gl@4.7.1` (JS + CSS), `https://unpkg.com/deck.gl@9.0.38/dist.min.js`, `https://cdn.socket.io/4.7.5/socket.io.min.js`, Google Fonts (`fonts.googleapis.com`, `fonts.gstatic.com`). The **browser** needs internet access to them; without it the page does not render the map. Unverified offline.
- **Public data services used by the browser** (defaults in `config.py`): GeoServer WMS `https://ahocevar.com/geoserver/wms` (layer `topp:states`) AWS terrarium DEM tiles `https://s3.amazonaws.com/elevation-tiles-prod/terrarium/...` and Esri World Imagery satellite tiles `https://server.arcgisonline.com/...`. Override them with `GEOSERVER_WMS_URL`, `GEOSERVER_WMS_LAYERS`, `TERRAIN_DEM_URL` and `SATELLITE_TILE_URL`.

## Docker build

- `services/dashboard/Dockerfile` sits at the service root (it was moved from `build/Dockerfile`; the old compose `build/` context could not build the app). It uses base `python:3.11-slim`, `WORKDIR /app`, installs `requirements.txt`, then runs `COPY . .`, `EXPOSE 5000` and `CMD ["python", "app.py"]`. It declares no `USER`, so the process runs as root, and no `HEALTHCHECK`.
- `.dockerignore` excludes venvs, caches, `.env`, `videos/` and `video_source/`.
- Build from the repository root: `docker compose build dashboard` (image `custo-web:latest`). Throw-away copy: `docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated build dashboard` (image `custodes-isolated/custo-web:latest`).
- More: [Dockerfiles](../operations/dockerfiles.md).

## Standalone startup

From the repository root (commands follow `compose.yaml`; details in [Startup scenarios](../operations/startup-scenarios.md) and [Docker commands](../operations/docker-commands.md)):

```bash
docker compose up -d --build dashboard            # dashboard + hub (depends_on)
docker compose up -d --build --no-deps dashboard  # dashboard only; hub elsewhere or absent
docker compose -f compose.yaml -f compose.dev.yaml up --build dashboard   # live source mount
docker compose -f compose.yaml -f compose.dev.yaml restart dashboard      # after editing code
```

Then open `http://localhost:5000`.

Natively (from `services/dashboard/`). The old venvs in `dashboard_service/.venv` and `dashboard_service/service/.venv` cannot be relocated, so create a new one:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py                                   # hub expected at ws://localhost:8765
HUB_ENABLED=0 python app.py                     # without the hub
```

## Tests and health verification

- **Health:** there is no Docker `HEALTHCHECK`. Check `GET /` (page) and `GET /api/hub` (`enabled`, `connected`, `last_error`).
- **Verified 2026-11-01** (see [Testing](../operations/testing.md)):
  - `tests/smoke/compose-smoke.sh` (isolated copy, all profiles): dashboard `GET /` 200; dashboard → hub websocket connected (`/api/hub`); dashboard → hub `snapshot.jpg` proxy 200 `image/jpeg`; detector "output dashboard ready" against `http://dashboard:5000`.
  - `compose.dev.yaml` in isolation: the source mount is visible live and `GET /` returns 200.
  - Native run from `services/dashboard/` with `HUB_ENABLED=0`: `GET /` 200, and `default_load/` was auto-loaded.
  - `services/camera-hub/tests/test_dashboard.sh` tests the **hub's** console, not this service.
- **Unit test** `tests/test_hub_scene.py` (offline, `HUB_SCENE` selection): 4/4 passed on 2026-11-25 in the `custo-web` image. Run `python3 services/dashboard/tests/test_hub_scene.py`.
- **Manual scripts** (not run in this pass): `test/manual_push_test.py` (sphere push, needs a running dashboard) and `test/hub_import_test.py` (needs a running hub, default `ws://localhost:8765`). The usage text of `manual_push_test.py` says `tests/manual_push_test.py`, but the folder is `test/`.
- Consumers that may break when this service changes: `static/js/dashboard.js`, `static/js/deck_layers.js`, the detector's `detector/outputs/dashboard.py`, and the detector's stand-in `tools/mock_dashboard.py`.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Map shows no hub scenes, `/api/hub` `connected: false` | Hub not running, or wrong `HUB_WS_URL` | In compose keep `ws://hub:8765`. For a hub on the host use `ws://host.docker.internal:8765` plus `--no-deps`. **Never** use `localhost` inside the container |
| Camera cards say stream stalled | Hub HTTP not reachable at `HUB_HTTP_URL`, or no frame for `HUB_STREAM_TIMEOUT_S` | Check `HUB_HTTP_URL`, then hub `/api/health` |
| Page loads but no map | Browser cannot reach unpkg / cdn.socket.io / Google Fonts | Give the browser internet access (no vendored copies exist) |
| `docker compose up` (without `--build`) runs old behaviour | The local `custo-web:latest` image dates from 2026-07-05, before the current dashboard code | `docker compose up -d --build dashboard` |
| Native run shows no video clips | Clips still at `dashboard_service/service/video_source/` | See "Volumes and bind mounts" |
| `Conflict ... container name "/custo-web"` | Another `custo-web` container exists, for example from the old `dashboard_service` compose project (none existed on 2026-11-01, `docker ps -a`) | Remove it only with the owner's approval, then start from the root `compose.yaml` |
| Voxels arrive (count in the Detections panel) but appear far from the cameras | The map shows "all scenes" (or another scene), and the voxel `i,j,k` keys are placed in the box of the scene on the map (the first one when all are shown) | Pick the detector's scene in the scene picker, or start with `HUB_SCENE=<scene name>` |
| Detector `info` / `detections` messages have no effect | No handler (see limitations) | Not fixable by configuration |

## Known limitations

- The detector emits `detector_info` (channel `info` is enabled in the committed `services/detector/config.yaml`) and optionally `detection_update`. The dashboard has **no handler** for either, so they are dropped. This was verified by searching the `.py` and `.js` sources earlier and is still listed in the reorganization facts.
- `HubClient` logs hub errors from field `error`, but the hub sends `message`, so it falls back to printing the whole dict (`hub_client.py`, `_note_error` call).
- It runs on the Werkzeug development server (`allow_unsafe_werkzeug=True`, Socket.IO `async_mode="threading"`, `cors_allowed_origins="*"`).
- The front end depends on public CDNs, and the GeoServer and DEM defaults depend on public internet services.

## Proposed (not implemented)

- Code comments in `app.py` suggest a production server ("gunicorn + eventlet") for real deployments. This is not configured anywhere.
- Handlers for `detector_info` / `detection_update`: open item in [Documentation audit findings](../tasks/documentation-audit-findings.md), tracked from the [Backlog](../tasks/backlog.md) ("unhandled detector events").

## Unverified

- The real stack on host port 5000 with the real hub-state volume (not started on purpose).
- Browser rendering without internet access.
- The `VIDEO_FOLDER=../../dashboard_service/service/video_source` workaround (inferred from code).
