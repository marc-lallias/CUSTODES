---
type: service
status: current
confidence: verified
service_id: dashboard
---
# Service: Dashboard ("Scene Inspector")

## Responsibility

Web map of the scene: a Flask + Flask-SocketIO server that turns scene and camera geometry into deck.gl `LayerSpec`s and pushes them live to browsers. It imports scenes and poses from the [camera hub](camera-hub.md), proxies the hub's camera streams, and draws the live detection voxels sent by the [detector](detector.md).

It does not own scenes (the hub does) and does not detect anything.

## Implementation locations

- Source: `dashboard_service/service/`
  - `app.py` — `create_app()`: HTTP routes, `default_load/` auto-load, `HubClient` start; `socketio.run(...)` in `__main__`.
  - `config.py` — `Config` (env vars).
  - `socket_events.py` — Socket.IO handlers and `publish_scene`.
  - `hub_client.py` — `HubClient`, reconnecting WebSocket client of the hub.
  - `hub_source.py` — `HubImport` / `HubSceneSource`: hub shapes → `JsonSceneSource`.
  - `dashboard.py`, `models.py`, `py_deck_map.py` — state and LayerSpec building.
  - `voxel_store.py`, `voxel_grid.py` (`CELL_M = 10.0`) — live voxel layer.
  - `frustum_overlap.py`, `scene_source.py`, `scene_json_source.py`, `geoserver_client.py`, `realtime.py` (`SpherePusher` demo), `video_library.py`.
  - `send_voxels.py` — manual Socket.IO producer of `voxel_update` for testing.
  - Front end: `templates/index.html`, `static/js/dashboard.js`, `static/js/deck_layers.js`, `static/css/dashboard.css`.
- Entry point: `python app.py`.
- Dockerfile / Compose: `dashboard_service/service/build/Dockerfile` and `build/docker-compose.yml` (service `web`, container `custo-web`). The README describes them at the service root and under a `web_dashboard/` folder; both descriptions are outdated.
- Dependencies: `requirements.txt` (Flask-SocketIO stack, `websockets>=10.4`, …).

## Runtime

- Port: `DASHBOARD_PORT` (default 5000), host `DASHBOARD_HOST` (default `0.0.0.0`). Compose publishes `5000:5000`.
- Environment (`config.py`): `DASHBOARD_HOST`, `DASHBOARD_PORT`, `SECRET_KEY`, `GEOSERVER_WMS_URL`, `GEOSERVER_WMS_LAYERS`, `TERRAIN_DEM_URL`, `SPHERE_HZ`, `VOXEL_CELL_M`, `VOXEL_RESET_AFTER`, `OVERLAP_MIN_COUNT`, `OVERLAP_MAX_COUNT`, `OVERLAP_MAX_CUBES`, `CAMERA_DOME_M`, `HUB_ENABLED`, `HUB_WS_URL` (default `ws://localhost:8765`), `HUB_HTTP_URL` (default `http://localhost:8080`), `HUB_RECONNECT_S`, `HUB_STREAM_TIMEOUT_S`, `VIDEO_FOLDER` (default `video_source`).
- Compose sets `HUB_WS_URL=ws://host.docker.internal:8765`, `HUB_HTTP_URL=http://host.docker.internal:8080`, `VIDEO_FOLDER=/app/videos`, `extra_hosts: host.docker.internal:host-gateway`.
- Volume: `./videos:/app/videos:ro` (read-only clips). Local runs use `video_source/` (gitignored runtime data).
- Health check: none declared.
- External browser dependencies (`templates/index.html`): MapLibre GL 4.7.1 and deck.gl 9.0.38 from unpkg, Google Fonts. Server-side defaults point at a public GeoServer WMS and an AWS terrarium DEM tile set (`config.py`).

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera hub](camera-hub.md) WS | [Hub WebSocket API](../contracts/hub-websocket-api.md) (`list` + `registry_event` only, no frames) | `hub_client.py` |
| Out (HTTP proxy) | Hub REST | [Hub REST API](../contracts/hub-rest-api.md) `stream.mjpg`, `snapshot.jpg` | `app.py:_proxy_hub` |
| In (Socket.IO) | [Detector](detector.md), `send_voxels.py` | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `socket_events.py` |
| In/out (Socket.IO) | Browser | [Dashboard browser Socket.IO](../contracts/dashboard-browser-socketio.md) | `socket_events.py`, `static/js/dashboard.js` |
| In (HTTP) | Browser | [Dashboard HTTP API](../contracts/dashboard-http-api.md) | `app.py` |
| In (files) | Operators | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) via `default_load/` | `app.py`, `default_load/*.json` |

## Important workflows

- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
- [Camera pose update from a node](../flows/camera-pose-update.md)

## Testing and change impact

- Manual scripts only: `test/manual_push_test.py` (sphere push), `test/hub_import_test.py` (needs a running hub). See [Testing](../operations/testing.md).
- Consumers that may break: `static/js/dashboard.js`, `deck_layers.js`, the detector's `outputs/dashboard.py`, detector stand-in `tools/mock_dashboard.py`.

## Unknowns / evidence

- The detector emits `detector_info` (enabled in the committed `config.yaml`) and optionally `detection_update`. The dashboard has **no handler** for either (verified by search of `.py` and `.js` sources), so they are dropped.
- `HubClient` logs hub errors from field `error`, but the hub sends `message` — it falls back to printing the whole dict (`hub_client.py` `_note_error` call).
