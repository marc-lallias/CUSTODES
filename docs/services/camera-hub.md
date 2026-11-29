---
type: service
status: current
confidence: verified
service_id: camera-hub
---
# Service: Camera hub

> **Layout (2026-11-01):** the hub moved from `camera_service/service/hub/` to `services/camera-hub/` and is now the `hub` service of the single root `compose.yaml` (project `custodes`). Its local state was **not** moved (see [Persistent state](#persistent-state-volumes-and-bind-mounts)). Background: [Reorganization report](../architecture/reorganization-report.md), [ADR 0001](../decisions/0001-single-root-compose-project.md).

## Purpose and responsibilities

Owns **scenes** (a GPS-anchored cube of watched space) and the **cameras** inside them. It keeps one frame source per camera and re-publishes every camera's frames with a corrected real-life timestamp. It is the system's source of truth for scenes and camera poses.

It does **not** detect anything, and it does not render the deck.gl map (that is the [dashboard](dashboard.md)).

It has its own browser console at `/` (`templates/dashboard.html`, `static/app.js`). The console uses REST for edits and keeps a WebSocket subscription with `payload: "none"` for telemetry and live scene/camera updates (`static/app.js:connectWs`).

## Internal architecture

One Python process, three parts (`services/camera-hub/app.py:main`):

```
infra/cameras/*.json ─┐                       ┌─ HubWebsocketServer :8765 ──▶ dashboard, detector, consumer, console
STATE_DIR/scenes.json ┼─▶ SceneStore ─▶ CameraRegistry ─┤
source_mp4/*.mp4 ─────┘        │        ├ FileFrameSource (mp4, paced)  └─ Flask app (waitress thread) :8080 ──▶ browser, dashboard proxy
camera nodes / skysim ◀── ws ──┘        └ RemoteFrameSource (ws client)        console, REST, MJPEG, tiles, map renders
```

- The asyncio loop owns the cameras and the WebSocket server. HTTP runs on waitress in a daemon thread (`serve_http`; Flask dev server only if waitress is missing). Registry changes from HTTP are scheduled on the loop.
- Start order in `main`: `SceneStore.load()` → `import_descriptors()` → `registry.reconcile()` → `store.save()` → `ws_server.start()` → HTTP thread. Shutdown on SIGINT/SIGTERM saves the store (`store.save(force=True)`).

| Component | File | Role |
|---|---|---|
| `Settings`, `main` | `app.py` | env vars, wiring, xvfb start (`start_xvfb_if_needed`) |
| `SceneStore` | `store.py` | scenes + cameras, persisted to `STATE_DIR/scenes.json`; imports descriptors from `CAMERAS_DIR` |
| `Scene`, `CameraSpec` | `model.py` | cubes, poses, FOV geometry |
| `CameraRegistry` | `registry.py` | one frame source per camera, `notify()` → `registry_event`, `sync_restart`, node pose application |
| `FileFrameSource`, `RemoteFrameSource`, `FrameSource` | `sources/file_source.py`, `sources/remote_source.py`, `sources/base.py` | mp4 playback paced to real time; WebSocket client to a node (reconnect, clock sync, pose poll); fan-out and latest-frame slot |
| `HubWebsocketServer`, `ClientSession`, `Subscription` | `hub_ws.py` | consumer WebSocket API |
| `create_app` | `web.py` | REST, MJPEG, snapshots, GeoJSON, tile proxy, map renders |
| `FrameHeader`, `pack_frame` | `protocol.py` | binary frame envelope |
| `MapRenderer` | `mapview.py` (+ `visualize.py`, `map_manager.py`, `scene_model.py`, `src_shim.py`, `geo.py`) | OSM tiles, 3D/top/flat PNG renders with Pillow fallback, tile cache under `STATE_DIR/map` |
| interactive export | `render_scene_html.py` | run as a subprocess for `/api/map/scene.html` (see [Known limitations](#known-limitations)) |

## Source entry points

- Source folder: `services/camera-hub/`.
- Process: `python app.py` (Dockerfile `CMD ["python", "app.py"]`, `WORKDIR /app`).
- Native launcher: `services/camera-hub/run.sh` (see [Standalone startup](#standalone-startup)).
- Dependencies: `services/camera-hub/requirements.txt` (pinned: Flask 3.1.3, waitress 3.0.2, websockets 17.0.1, opencv-python-headless, numpy, pyvista 0.48.4, vtk 9.6.2, matplotlib, pillow, requests, ...).
- Service README: `services/camera-hub/README.md` (scenes, timestamps, WebSocket API, REST, map, tile policy, configuration).
- Not imported by the running hub: `base.py`, `file_source.py`, `remote_source.py` at the folder root (older copies; `registry.py` imports only `sources.*`) and `consumer.py` (a client copy; see [Example hub consumer](hub-consumer-example.md)).

## Dependencies on other services

- **Startup:** none. `hub` has no `depends_on` in `compose.yaml`; it starts and serves with zero cameras reachable. Services that depend on it (`dashboard`, `detector`, `consumer`) use `condition: service_started` only and reconnect by themselves. See [Startup dependencies](../architecture/startup-dependencies.md).
- **Runtime, outbound (optional):**
  - every `kind: remote` camera URL: [camera nodes](camera-node.md) (`ws://pi-mock-1:8000`, `ws://pi-mock-2:8000` in Compose) and [skysim](skysim.md) (`ws://skysim:6000`..`6003` with profile `sim`). `RemoteFrameSource` retries with backoff 1 s doubling to 30 s, `ping_interval=20`, clock sync every 60 s, pose poll every 15 s (`sources/remote_source.py`). A camera that cannot be reached shows `reconnecting`.
  - an OSM-compatible tile server over HTTPS for the server-side map renders, unless `MAP_OFFLINE=1`.
- **Runtime, inbound:** [dashboard](dashboard.md) (WebSocket + HTTP proxy), [detector](detector.md) (WebSocket), [example consumer](hub-consumer-example.md) (WebSocket), browsers (console, REST, MJPEG).
- The two mock nodes are **not** in the committed descriptor (`infra/cameras/cameras.json` defines only the mp4 cameras `zenith` and `north_east`). They become hub cameras only when added through the console or REST, or if the hub state volume already contains them (contents not inspected).

## Protocols and contracts

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera node](camera-node.md), [skysim](skysim.md) | [Camera node protocol](../contracts/camera-node-protocol.md) | `sources/remote_source.py` |
| In (server) | [Dashboard](dashboard.md), [Detector](detector.md), [example consumer](hub-consumer-example.md), hub console | [Hub WebSocket API](../contracts/hub-websocket-api.md) | `hub_ws.py` |
| Out (frames) | WebSocket subscribers | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `protocol.py`, `hub_ws.py:Subscription` |
| In (server) | Browser, [Dashboard](dashboard.md) MJPEG/snapshot proxy | [Hub REST API](../contracts/hub-rest-api.md) | `web.py` |
| In (files) | Operators | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) | `store.py`, `infra/cameras/cameras.json` |

## Environment variables

Read by `app.py:Settings` and `start_xvfb_if_needed`, and by module-level code in `mapview.py`. "Compose" is the value resolved by `docker compose config hub`; "Image" is a Dockerfile `ENV`.

| Variable | Code default | Compose (`compose.yaml`) | Meaning |
|---|---|---|---|
| `CAMERAS_DIR` | `/data/cameras` | `/data/cameras` (image too) | descriptor folder |
| `VIDEO_DIR` | `$CAMERAS_DIR/source_mp4` | `/data/cameras/source_mp4` | mp4 files for `kind: file` cameras |
| `STATE_DIR` | `/data/state` | `/data/state` | `scenes.json`, `map/` |
| `HTTP_HOST` / `WS_HOST` | `0.0.0.0` | not set | bind addresses |
| `HTTP_PORT` | `8080` | `8080` | console, REST, MJPEG |
| `WS_PORT` | `8765` | `8765` | consumer WebSocket API |
| `WS_PUBLIC_URL` | `""` | `${WS_PUBLIC_URL:-}` (empty) | WS address handed to browsers; empty = page host name + `WS_PORT` (`static/app.js:wsUrl`) |
| `JPEG_QUALITY` | `80` | `80` | encode quality for mp4 sources |
| `MAX_FPS` | unset | commented out | cap mp4 playback |
| `MAX_WIDTH` | `1280` | `1280` | downscale wider frames |
| `HTTP_THREADS` | `64` | `64` | waitress threads; every open MJPEG feed holds one |
| `MAP_OFFLINE` | `false` | commented out (`run.sh` sets `0`) | never fetch tiles |
| `MAP_CACHE_TTL` | `20.0` | not set | map render cache, seconds |
| `USE_PYVISTA` | `true` | not set | `0` = always Pillow renderer |
| `LOG_LEVEL` | `INFO` | `INFO`; `DEBUG` with `compose.dev.yaml` | log level |
| `PYVISTA_OFF_SCREEN` | `true` | image `true` | off-screen VTK; also gates the xvfb attempt (with `DISPLAY`) |
| `MAP_TILE_PROVIDER` | `osm` | `${MAP_TILE_PROVIDER:-osm}` | `osm`, `carto-light`, `carto-dark`, `opentopo`, `esri-imagery` (`mapview.py:TILE_PROVIDERS`) |
| `OSM_TILE_URL` | preset URL | commented out | full tile template, wins over the preset |
| `MAP_TILE_MIN_INTERVAL` | `0.5` | image `0.5` | seconds between tile requests |
| `MAP_ATTRIBUTION` | preset | commented out | attribution text |
| `OSM_USER_AGENT` | `""` (image `""`) | `${OSM_USER_AGENT:-custodes-camera-hub/1.0 (<owner contact>)}` | required by the OSM tile policy; empty = the hub does not fetch from `tile.openstreetmap.org` (other tile servers get the fallback UA `camera-hub/1.0 (+set OSM_USER_AGENT ...)`; `mapview.py:FALLBACK_UA`, `_is_osm`) |

- Image-only `ENV` consumed by Python/Mesa, not by hub code: `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1`, `LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe`.
- Overridable from a root `.env` (see `.env.example`): `WS_PUBLIC_URL`, `OSM_USER_AGENT`, `MAP_TILE_PROVIDER`, `HUB_STATE_VOLUME` (volume name). The other values are literals in `compose.yaml`.
- `services/camera-hub/README.md` lists `TILE_WORKERS`; no hub code reads it (grep, 2026-11-01). Treat it as documentation drift.

## Ports

| Port | Protocol | Inside the container | Host (`compose.yaml`) | Reached by other containers as |
|---|---|---|---|---|
| 8080 | HTTP (console, REST, MJPEG, tiles, renders) | `HTTP_PORT` | `8080:8080` | `http://hub:8080` |
| 8765 | WebSocket (consumer API) | `WS_PORT` | `8765:8765` | `ws://hub:8765` |

- `EXPOSE 8080 8765` in the Dockerfile. With `infra/compose.isolated.yaml` no host port is published (`ports: !reset []`).
- A natively started hub (`run.sh`) binds the same host ports, so it cannot run at the same time as the Compose `hub`.

## Docker network and DNS

- Network: `custodes_default` (Compose default network of project `custodes`, confirmed by `docker compose config`).
- DNS name for peers: the service name **`hub`**. The container is also named `camera-hub` (`container_name`), kept from the old project so a duplicate cannot start silently; use the service name in URLs (the isolated overlay resets `container_name`).
- A hub running **on the Docker host** is reached from containers as `host.docker.internal` (the `dashboard` and `detector` services declare `extra_hosts: host.docker.internal:host-gateway`); see `.env.example`.

## Persistent state, volumes and bind mounts

| Mount | Target | Mode | Stateful | Notes |
|---|---|---|---|---|
| `./infra/cameras` (bind) | `/data/cameras` | `ro` | no | `cameras.json` + `skysim-scene.json` (the scene shared with [skysim](skysim.md): four remote cameras at `ws://skysim:6000`–`6003`, imported at startup like any descriptor) + `source_mp4/camera_0..3.mp4` (about 40 MB each) |
| `hub-state` (named volume) | `/data/state` | rw | **yes** | `scenes.json`, `map/` tile cache and rasters |
| `./research/detection_service/src` (bind) | `/app/src` | `ro` | no | **commented out** in `compose.yaml` and `compose.dev.yaml`; makes the renderer use the project's own `Scene`/`Camera` classes (`services/camera-hub/README.md`, "Using your own project code") |

- The named volume is declared `hub-state: name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}`. It resolves to the **existing** volume `camera-hub_hub-state` created by the old `camera-hub` project. Compose reuses it and prints a non-fatal warning that the volume was created for project `camera-hub`. This is expected. Changing `HUB_STATE_VOLUME` starts the hub on a new, empty volume. The volume contents were not inspected during the reorganization.
- `infra/compose.isolated.yaml` replaces `/data/state` with a tmpfs and renames the volume `custodes-isolated_hub-state`, so an isolated run never touches the real one.
- **Native runs** keep state in `services/camera-hub/state/` (ignored by Git through the `*state*` pattern in `.gitignore`; the folder does not exist yet). The pre-move native state (about 32 MB) is still at `camera_service/service/hub/state/` and was deliberately not moved. Moving it needs the owner's approval: `mv camera_service/service/hub/state services/camera-hub/state`.
- The image no longer bakes local state in: `services/camera-hub/.dockerignore` excludes `state/`, `tests/`, `*.md`, `.env`, venvs and caches.
- **DESTRUCTIVE, approval only:** `docker compose down -v`, `docker volume rm camera-hub_hub-state` or any volume prune would delete the scenes and the tile cache. Do not run them as part of normal work.

## Required external hardware and software

- No camera hardware. Video comes from mp4 files (`infra/cameras/source_mp4/`) or from camera nodes over the network.
- **Map tiles:** the server-side renders (3D, top, flat) fetch tiles from an OSM-compatible server. The OSM tile usage policy needs a User-Agent that names the application and gives a contact (`OSM_USER_AGENT`), or the server answers 403. Without it the hub does not call OSM and draws the geometry on plain ground (`mapview.py`, README "Tiles and the OSM usage policy"). `MAP_OFFLINE=1` or `OSM_TILE_URL` (your own server) avoid the public servers. The console's interactive Leaflet map fetches tiles from the browser instead.
- **OpenGL for VTK:** the image ships OSMesa, Mesa DRI and xvfb. A native run without a GL stack falls back to the Pillow renderer (`X-Render-Backend` response header).
- Python 3.12 (image base `python:3.12-slim-bookworm`).

## Docker build

See [Dockerfiles](../operations/dockerfiles.md) for the layer-by-layer description.

```bash
# from the repository root
docker compose build hub                              # -> camera-hub:latest
docker build -t camera-hub:latest services/camera-hub # same image without Compose
```

- Base `python:3.12-slim-bookworm`; apt packages for VTK/OpenCV (`libgl1`, `libglx-mesa0`, `libgl1-mesa-dri`, `libosmesa6`, `libglib2.0-0`, `libsm6`, `libxext6`, `libxrender1`, `libxt6`, `xvfb`, `fonts-dejavu-core`) and `curl` for the health check. `requirements.txt` is copied first, so code edits do not reinstall VTK.
- Runs as root (no `USER`). Image size 1.41 GB (isolated build, 2026-11-01). `Cmd`, `WorkingDir`, `ExposedPorts` and `Healthcheck` are identical to the pre-move image `camera-hub-hub`.

## Standalone startup

Commands for every scenario: [Startup scenarios](../operations/startup-scenarios.md), [Docker commands](../operations/docker-commands.md).

**With Compose** (from the repository root):

```bash
docker compose up -d --build hub                      # the hub alone (it has no dependencies)
docker compose up -d --no-deps hub                    # same effect; --no-deps only matters for services that have depends_on
docker compose up -d --build hub pi-mock-1 pi-mock-2  # hub + the two mock camera nodes
docker compose logs -f hub
docker compose -f compose.yaml -f compose.dev.yaml up -d hub   # LOG_LEVEL=DEBUG
```

Then open <http://localhost:8080>. To use a mock node as a camera, add it to a scene from the console or over REST, with the URL as the **hub container** sees it:

```bash
curl -X POST localhost:8080/api/scenes/<scene_id>/cameras -H 'Content-Type: application/json' \
  -d '{"camera_id":"pi_mock_1","kind":"remote","url":"ws://pi-mock-1:8000",
       "gps_camera_position":[47.9,1.9,100.0],"azimuth":0,"elevation":30,"fov_degrees":60}'
```

(This body is the one `tests/smoke/compose-smoke.sh` uses; `<scene_id>` comes from `GET /api/scenes`.)

**Natively** with `services/camera-hub/run.sh`:

- It `cd`s to its own folder and sets `CAMERAS_DIR=../../infra/cameras`, `VIDEO_DIR=../../infra/cameras/source_mp4`, `STATE_DIR=./state`, `HTTP_PORT=8080`, `WS_PORT=8765`, `MAP_OFFLINE=0` and an `OSM_USER_AGENT` with the owner's contact, then runs `python app.py`.
- **Legacy-state guard:** if `./state` does not exist and `../../camera_service/service/hub/state` does, it prints where the old state is and the `mv` command, then exits with status 1 (verified 2026-11-01: it refuses today, because the legacy folder still exists). Otherwise it creates `./state` and starts.
- `python` must have the hub requirements installed. The old venv `camera_service/.venv` cannot be relocated; create a new one, for example:

```bash
python3 -m venv services/camera-hub/.venv              # Python 3.12, as in the image
services/camera-hub/.venv/bin/pip install -r services/camera-hub/requirements.txt
PATH="$PWD/services/camera-hub/.venv/bin:$PATH" services/camera-hub/run.sh
```

- A throw-away native run that does not touch any real state (the same pattern the tests use):

```bash
cd services/camera-hub && CAMERAS_DIR=../../infra/cameras STATE_DIR=/tmp/hub-scratch MAP_OFFLINE=1 python app.py
```

- From a native hub, a Compose mock node is reached through its published port (`ws://localhost:8001`, `ws://localhost:8002`), and skysim (on the host) as `ws://127.0.0.1:6000`..`6003`.

## Tests and health verification

**Health:**

- The image `HEALTHCHECK` runs `curl -fsS http://localhost:8080/api/health` (interval 30 s, timeout 5 s, start period 30 s, 3 retries). `docker compose ps hub` shows `(healthy)`.
- `curl -fsS http://localhost:8080/api/health` returns `status`, `uptime_s`, `server_time`, `scenes`, `cameras`, `live`, `consumers`, `websocket_url`, `last_sync_restart` (`web.py:health`). `/api/stats` (`streams_open`, `http_threads`, `map_backend`, `map_error`, `tile_error`, `tiles`, consumers, registry snapshot; `web.py:stats`) and `/api/consumers` (connected WebSocket clients) help further.
- Isolated copy: `docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated exec hub curl -fsS http://localhost:8080/api/health`.

**Test results (2026-11-01, after the move):**

| Test | Command (repository root) | Result |
|---|---|---|
| Compose smoke test (isolated, all profiles) | `tests/smoke/compose-smoke.sh` | 27/27 passed: hub healthy, mounts, `/api/health`, sample scene imported, hub → `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000`, `ws://skysim:6000` `hello`, remote cameras added over REST receive frames (`ts_source` `sensor_corrected`), dashboard and detector connected |
| Reconnection of `RemoteFrameSource` against the real node | `python tests/integration/test_reconnect.py` | 12/12 passed |
| Edge cases | `python services/camera-hub/tests/test_edge.py` | 13/19; the 6 failures expect cameras `camera_1`/`camera_3`, which the committed descriptor does not define (pre-existing test/data mismatch) |
| Console and endpoints | `bash services/camera-hub/tests/test_dashboard.sh` | page, static assets, `/api/health`, `/api/cameras`, `/api/consumers`, `/api/map/geojson`, `/api/stats` all 200; map render 3d/top/flat 200; its `camera_1` MJPEG/restart checks fail (same mismatch) |
| Node + hub + consumer | `bash tests/integration/integration_test.sh` | runs; consumer got about 180 frames per camera; its "add the pi over REST" step posts to `/api/cameras`, which is not a route (HTTP 405), pre-existing |
| Tiles, orientation | `python services/camera-hub/tests/test_tiles.py`, `test_orientation.py` | ImportError `from geo import CameraConfig` (no longer in `geo.py`), pre-existing |

- The native tests start their own hub on host ports 8080/8765 (`integration_test.sh` also a node on 8000; `test_reconnect.py` a node on 8123). Do not run them while the Compose `hub` publishes those ports. They write `/tmp/state` and `/tmp/hub.log`; `test_dashboard.sh` starts with `rm -rf /tmp/state`.
- The "Verified" section of `services/camera-hub/README.md` (for example "test_edge.py, 20/20") predates the current descriptor and does not match the results above.
- More: [Testing](../operations/testing.md).

## Troubleshooting

| Symptom | Likely cause | What to check / do |
|---|---|---|
| `run.sh: the hub's local state is still at ...` and exit 1 | legacy-state guard | Expected while `camera_service/service/hub/state/` exists. Moving it needs the owner's approval (command above). |
| Container name conflict for `camera-hub` | another container already uses that name (for example from the old `camera-hub` project) | `docker ps -a --filter name=camera-hub`; removing it needs approval. |
| Port 8080 or 8765 already in use | a native hub or another program on the host | `ss -ltnp \| grep -E ':(8080\|8765)'`; stop the other hub first, or use the isolated overlay. |
| Hub starts with no scenes after the move | `HUB_STATE_VOLUME` changed, or a native run with an empty `./state` | `docker compose config` should show `name: camera-hub_hub-state`. |
| Warning `volume "camera-hub_hub-state" already exists but was created for project "camera-hub"` | volume reused on purpose | None needed (non-fatal). |
| Remote camera stays `reconnecting` | URL as seen from the hub is wrong (`localhost` inside a container is the hub itself) | In Compose use `ws://pi-mock-1:8000` / `ws://skysim:6000`; test with the `WS_HELLO` snippet of `tests/smoke/compose-smoke.sh` via `docker compose exec hub python -c ...`. |
| Rendered map has no basemap, `/api/stats` reports a tile problem | `OSM_USER_AGENT` empty or placeholder (403), or no internet | Set `OSM_USER_AGENT` with a real contact, or `OSM_TILE_URL`, or `MAP_OFFLINE=1`. |
| Console shows no live telemetry from a remote browser | browser cannot reach `ws://<page host>:8765` | Set `WS_PUBLIC_URL` (proxy or other host name). |
| Console or API freezes with many MJPEG viewers | waitress threads used up | `/api/stats`; raise `HTTP_THREADS`. |
| Flat-looking renders, `X-Render-Backend` says Pillow | VTK has no GL context | Expected fallback in a native run without OSMesa/xvfb. |
| `/api/map/scene.html` fails | `render_scene_html.py` imports `vendor.map_manager`/`vendor.visualize`, but there is no `vendor/` package | Known pre-existing bug, not fixed. |
| A camera node's pose is ignored | pose with `position` (local ENU) but no GPS | Use `gps_camera_position` (`registry.py` logs a warning). |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update from a node](../flows/camera-pose-update.md)

## Change impact

Clients that may break on a WebSocket or frame-header change: `services/dashboard/hub_client.py`, `services/detector/detector/hub_client.py`, `services/hub-consumer/consumer.py`, the hub console `services/camera-hub/static/app.js`, and `services/detector/tools/mock_hub/hub_ws.py`. The last one is a byte-identical copy of `services/camera-hub/hub_ws.py` (checked with `cmp`, 2026-11-01), SHA-256-pinned by `services/detector/tests/test_integration.py:test_hub_ws_py_is_the_file_that_was_shared`. A hub change will not fail that test; the copy just drifts. See [Duplicated code](../architecture/code-copies.md).

## Known limitations

- `render_scene_html.py` needs a `vendor/` package that does not exist, so `/api/map/scene.html` probably fails (pre-existing).
- `test_tiles.py`/`test_orientation.py` import `geo.CameraConfig`, which no longer exists; `test_edge.py`/`test_dashboard.sh` expect `camera_1`/`camera_3`; `integration_test.sh` posts to `/api/cameras` (405). All pre-existing.
- Root-level `base.py`, `file_source.py`, `remote_source.py` duplicate `sources/*` and are not imported (inferred from imports).
- After `sync_restart`, existing WebSocket subscriptions to mp4 cameras may stay bound to stopped sources (inferred from code, see [Synchronised mp4 restart](../flows/mp4-sync-restart.md)).
- `services/camera-hub/README.md` still shows an ENU `position` camera body in its REST example and mentions a node `--position` flag; the hub ignores ENU-only node poses and the node has no such flag.
- The README says "the three sample cameras load from `infra/cameras/`"; the committed descriptor defines two (`zenith`, `north_east`).

## Unverified

- The real stack on host ports with the real `camera-hub_hub-state` volume (not started during the reorganization, to avoid writing persistent data).
- Whether the legacy host-network container `detection-service-detector-1` (still running, `HUB_URL` default `ws://127.0.0.1:8765` per the old configuration) will connect to a new Compose hub once it publishes 8765 on the host. Inferred, not tested.
- The contents of `camera-hub_hub-state` (never mounted during verification).
