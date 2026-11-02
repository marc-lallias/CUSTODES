---
type: contract
status: current
confidence: verified
contract_id: dashboard-browser-socketio
---
# Contract: Dashboard ↔ browser (Socket.IO)

## Participants and intent

- Server: [Dashboard](../services/dashboard.md), `services/dashboard/socket_events.py`, `app.py`, `realtime.py`.
- Client: browser, `services/dashboard/static/js/dashboard.js` (`socket = io()`, same origin) and `deck_layers.js`.
- Purpose: deliver the scene as small JSON `LayerSpec`s (`{id, deck_type, data, props}`, per `models.py` / `services/dashboard/README.md`) and keep all open browsers in sync.

## Transport

- Socket.IO on the dashboard's HTTP port (default 5000; published as host port 5000 by the root `compose.yaml`, service `dashboard`, container `custo-web`), default namespace. No authentication.

## Client → server events

| Event | Payload | Effect |
|---|---|---|
| `connect` | — | server replies `snapshot` (+ `dynamic_layer` if voxels visible) |
| `toggle_layer` | `{"name","visible"}`; unknown names ignored (`LAYER_NAMES`) | broadcast `layers_updated` |
| `start_sphere` / `stop_sphere` | — | broadcast `sphere_state` |
| `select_hub_scene` | `{"scene_id"}` (`null` = all scenes) | `publish_scene` → `scene_reloaded`, or `import_error` |
| `load_json_scene` | `{"scene", "cameras"}` | suspends hub import, `publish_scene`, or `import_error` |
| `voxel_update`, `clear_voxels` | see [detector contract](detector-dashboard-socketio.md) | |

## Server → client events

| Event | Payload (verified keys) |
|---|---|
| `snapshot` | `dashboard.snapshot()` + `sphere_running` + `hub` (only when `HUB_ENABLED`; otherwise `hub` is `None` in `register_socket_events`, `app.py:128-131`) |
| `layers_updated` | `{"layers","state","overlap"}` (broadcast) |
| `scene_reloaded` | snapshot of the new scene (`publish_scene`) |
| `hub_scenes` | `hub_import.info()` |
| `dynamic_layer` | a LayerSpec (sphere demo or voxels) |
| `remove_dynamic_layer` | `{"id"}` |
| `sphere_state` | `{"running"}` |
| `import_error` | `{"error"}` |

## Verification

- Server: `socket_events.py:55-198`, `app.py:140-150, 277, 289`, `realtime.py:54,95`.
- Client: `static/js/dashboard.js` (`socket.on("scene_reloaded" | "hub_scenes" | "dynamic_layer" | "remove_dynamic_layer", …)` around lines 1150–1226).
- Tests: `services/dashboard/test/manual_push_test.py` (manual).

## Related flows

- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
