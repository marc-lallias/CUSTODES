---
type: flow
status: current
confidence: verified
flow_id: hub-scenes-to-dashboard
---
# Flow: Hub scenes and cameras to the dashboard map

## Trigger and goal

The dashboard starts, or anything changes in the hub (scene or camera added, edited, moved, paused, pose changed). Goal: every open dashboard shows the hub's current scenes and cameras without polling or page reloads.

## Sequence

1. **Startup.** `services/dashboard/app.py` optionally auto-loads `default_load/`, then starts `HubClient(Config.HUB_WS_URL, on_state=on_hub_state)` if `HUB_ENABLED`. In the root `compose.yaml`, `HUB_WS_URL` defaults to `ws://hub:8765` and `HUB_HTTP_URL` to `http://hub:8080` (hub service name); the dashboard `depends_on` the hub with `condition: service_started` only, so readiness comes from the reconnect loop below.
2. **Hub link.** `hub_client.py` connects, sends `{"op":"list"}`, and receives `{"op":"cameras","scenes","cameras"}`. It never subscribes to frames ([Hub WebSocket API](../contracts/hub-websocket-api.md)).
3. **Change.** The hub broadcasts `registry_event` after REST or WS mutations (`services/camera-hub/web.py`, `hub_ws.py`, `registry.py`). `HubClient` sets a refresh event; `_refresher` waits a settle delay and sends one `list`.
4. **Import.** `on_hub_state` → `hub_import.ingest(...)` (`hub_source.py:HubImport`). If a file-loaded scene suspended the hub, only `hub_scenes` is emitted. If the fingerprint is unchanged, nothing happens. Otherwise `hub_import.build()` produces a `HubSceneSource` (through `JsonSceneSource`, so frustums/overlap/voxel grid use the same code as file scenes).
5. **Publish.** `socket_events.publish_scene(...)` broadcasts `scene_reloaded` (with `recenter=False` for background refreshes) ([Dashboard browser Socket.IO](../contracts/dashboard-browser-socketio.md)).
6. **User choice.** A browser can emit `select_hub_scene {scene_id}` (or `null` for all). The server rebuilds and broadcasts, so every viewer follows the choice. `load_json_scene` suspends hub-driven redraws.
7. **Video.** The browser fetches `/api/cameras/<uid>/stream.mjpg` from the dashboard, which proxies to the hub's `HUB_HTTP_URL` ([Dashboard HTTP API](../contracts/dashboard-http-api.md), [Hub REST API](../contracts/hub-rest-api.md)).

```mermaid
sequenceDiagram
  participant H as Camera hub
  participant D as Dashboard server
  participant B as Browsers
  D->>H: list
  H-->>D: cameras {scenes, cameras}
  D-->>B: scene_reloaded
  H-->>D: registry_event (any change)
  D->>H: list (after settle delay)
  H-->>D: cameras
  D-->>B: scene_reloaded / hub_scenes
  B->>D: GET /api/cameras/<uid>/stream.mjpg
  D->>H: GET same path (proxy)
```

## Failure and recovery

- Hub down: `HubClient` reconnects every `HUB_RECONNECT_S` (default 5 s); repeated identical errors are logged once (`_note_error`). `GET /api/hub` reports `connected` and `last_error`.
- A camera without a position is skipped and logged (`source.skipped`).
- A callback exception does not kill the link (`_deliver`).

## Verification

- Source: `services/dashboard/app.py:255-330`, `hub_client.py:150-200`, `hub_source.py`, `socket_events.py:publish_scene`.
- Manual check: from `services/dashboard/`, `python test/hub_import_test.py --url ws://localhost:8765` against a hub on the host's port 8765; `curl localhost:5000/api/hub`.
- Compose check: `tests/smoke/compose-smoke.sh` verifies `GET /api/hub` reports `connected` with updates, and that a hub camera's `snapshot.jpg` is served through the dashboard proxy (27/27 passed on 2026-11-01, isolated copy).

## Impact of a change

Changing hub camera/scene view fields (`registry.camera_view`, `Scene.to_view`) affects `services/dashboard/hub_source.py` translation and the hub console `services/camera-hub/static/app.js`.
