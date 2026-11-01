---
type: service
status: current
confidence: verified
service_id: camera-hub
---
# Service: Camera hub

## Responsibility

Owns **scenes** (a GPS-anchored cube of watched space) and the **cameras** inside them, keeps one frame source per camera, and re-publishes every camera's frames with a corrected real-life timestamp. It is the system's source of truth for scenes and camera poses.

It does **not** detect anything, and it does not render the deck.gl map (that is the [dashboard](dashboard.md)). It has its own browser console (Flask template + `static/app.js`).

## Implementation locations

- Source: `camera_service/service/hub/`
  - `app.py` — `Settings` (env vars) and `main` wiring: `SceneStore`, `CameraRegistry`, `MapRenderer`, `HubWebsocketServer`, Flask app from `web.create_app`.
  - `hub_ws.py` — consumer WebSocket API (`ClientSession.dispatch`).
  - `web.py` — REST, MJPEG, map and tile routes.
  - `registry.py` — `CameraRegistry`: frame sources, `notify()` → `registry_event`, `sync_restart`, node pose application.
  - `store.py` — `SceneStore`, persisted to `STATE_DIR/scenes.json`.
  - `sources/file_source.py` (`FileFrameSource`, mp4 playback), `sources/remote_source.py` (`RemoteFrameSource`, WebSocket client to a node), `sources/base.py`.
  - `protocol.py` — `FrameHeader`, `pack_frame` (binary frame envelope).
  - `mapview.py`, `render_scene_html.py`, `src_shim.py`, `scene_model.py`, `visualize.py`, `map_manager.py`, `geo.py` — map rendering and tile cache.
- Entry point: `python app.py` (Dockerfile `CMD`); local helper `hub/run.sh`.
- Dockerfile: `camera_service/service/hub/Dockerfile` (python:3.12-slim-bookworm, OSMesa/xvfb for VTK).
- Compose: service `hub` (container `camera-hub`) in `camera_service/service/docker-compose.yml` (project name `camera-hub`).
- Dependencies: `hub/requirements.txt` (Flask, waitress, websockets, opencv-python-headless, numpy, pyvista, vtk, matplotlib, pillow, requests, …).

## Runtime

- Ports: HTTP `HTTP_PORT` (default 8080), WebSocket `WS_PORT` (default 8765). Compose publishes both as `8080:8080` and `8765:8765`.
- Environment (names from `app.py:Settings`, `mapview.py`): `CAMERAS_DIR`, `VIDEO_DIR`, `STATE_DIR`, `HTTP_HOST`, `HTTP_PORT`, `WS_HOST`, `WS_PORT`, `WS_PUBLIC_URL`, `JPEG_QUALITY`, `MAX_FPS`, `MAX_WIDTH`, `HTTP_THREADS`, `MAP_OFFLINE`, `MAP_CACHE_TTL`, `USE_PYVISTA`, `LOG_LEVEL`, `MAP_TILE_PROVIDER`, `OSM_TILE_URL`, `MAP_TILE_MIN_INTERVAL`, `MAP_ATTRIBUTION`, `OSM_USER_AGENT`, `PYVISTA_OFF_SCREEN`.
- Health check: Dockerfile `HEALTHCHECK` runs `curl -fsS http://localhost:8080/api/health`.
- Volumes (compose): `./cameras:/data/cameras:ro` (descriptors + `source_mp4/*.mp4`), named volume `hub-state:/data/state` (stateful: `scenes.json`, `map/` tile cache and rasters).
- Outbound: WebSocket client to every `kind: remote` camera URL; HTTP to an OSM-compatible tile server unless `MAP_OFFLINE`.

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera node](camera-node.md), [skysim](skysim.md) | [Camera node protocol](../contracts/camera-node-protocol.md) | `sources/remote_source.py` |
| In (server) | [Dashboard](dashboard.md), [Detector](detector.md), [example consumer](hub-consumer-example.md), hub console | [Hub WebSocket API](../contracts/hub-websocket-api.md) | `hub_ws.py` |
| Out (frames) | WebSocket subscribers | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `protocol.py`, `hub_ws.py:Subscription` |
| In (server) | Browser, [Dashboard](dashboard.md) MJPEG proxy | [Hub REST API](../contracts/hub-rest-api.md) | `web.py` |
| In (files) | Operators | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) | `store.py`, `cameras/cameras.json` |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update from a node](../flows/camera-pose-update.md)

## Testing and change impact

- Tests in `camera_service/test/` — see [Testing](../operations/testing.md). They hard-code `/home/claude/camera-service/...` paths and are not runnable from this checkout without edits.
- Consumers that may break on a WebSocket or header change: dashboard `hub_client.py`, detector `detector/hub_client.py`, `consumer/consumer.py`, hub console `static/app.js`, detector `tools/mock_hub/` (a copy of `hub_ws.py`).

## Unknowns / evidence

- `hub/base.py`, `hub/file_source.py`, `hub/remote_source.py` differ from `hub/sources/*`; `registry.py` imports only `sources.*`. The top-level copies look unused — **inferred**, not confirmed.
- The camera README shows a node config `{"position": [...], ...}` (local ENU). `registry.py` now logs a warning and **ignores** a pose with `position` but no GPS. The README example is outdated.
- `WS_PUBLIC_URL` is empty in compose; how browsers on other hosts reach port 8765 depends on deployment — Unknown.
