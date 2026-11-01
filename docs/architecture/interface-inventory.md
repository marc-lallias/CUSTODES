---
type: architecture
status: current
confidence: verified
---
# Interface inventory

Each edge links to one [contract note](../contracts/README.md). Addresses are the code defaults; how they are overridden is shown in the "Discovery" column.

| Producer / owner | Consumer | Protocol / address | Discovery | Payload/schema | Contract | Verified in |
|---|---|---|---|---|---|---|
| Camera node, skysim | Camera hub (`RemoteFrameSource`) | WebSocket, node `PORT` 8000; skysim 6000–6003 | camera `url` in hub store | JSON control + binary frames | [camera-node-protocol](../contracts/camera-node-protocol.md) | `pi/pi_camera_node.py`, `hub/sources/remote_source.py`, `skysim/node_server.py` |
| Camera hub | Dashboard, detector, consumer.py, hub console | WebSocket `ws://<host>:8765` | `HUB_WS_URL`; `hub.url`/`HUB_URL`; `--url`/`HUB_URL`; console `wsUrl()` | JSON ops, `registry_event` | [hub-websocket-api](../contracts/hub-websocket-api.md) | `hub/hub_ws.py` |
| Camera hub (also nodes) | WS subscribers | binary WS message | — | length + JSON header + JPEG | [camera-frame-envelope](../contracts/camera-frame-envelope.md) | `hub/protocol.py` |
| Camera hub | Hub console, dashboard proxy, healthcheck | HTTP `:8080` `/api/...` | `HUB_HTTP_URL` (dashboard) | JSON, JPEG, MJPEG, PNG | [hub-rest-api](../contracts/hub-rest-api.md) | `hub/web.py` |
| Detector, `send_voxels.py` | Dashboard | Socket.IO `http://<host>:5000` | `outputs[].url` / `DASHBOARD_URL` | `voxel_update`, `clear_voxels`, `detector_info`, `detection_update` | [detector-dashboard-socketio](../contracts/detector-dashboard-socketio.md) | `detector/detection-service/detector/outputs/dashboard.py`, `socket_events.py` |
| Dashboard | Browser | Socket.IO, same origin | `io()` | LayerSpecs, scene snapshots | [dashboard-browser-socketio](../contracts/dashboard-browser-socketio.md) | `socket_events.py`, `static/js/dashboard.js` |
| Dashboard | Browser | HTTP `:5000` | — | JSON, proxied MJPEG/JPEG, video files | [dashboard-http-api](../contracts/dashboard-http-api.md) | `dashboard_service/service/app.py` |
| Camera hub (owner), operators | Hub importer, dashboard `default_load/`, skysim, nodes | JSON files | `CAMERAS_DIR`, `default_load/`, `sim_config.yaml` `scene:` | scene descriptor | [scene-descriptor-json](../contracts/scene-descriptor-json.md) | `cameras/cameras.json`, `store.py`, `scene_json_source.py`, `skysim/scene.py` |
| skysim | Browser, healthcheck | HTTP/WS `:8090` | `network.viewer_port` | JSON, JPEG, MJPEG | [skysim-viewer-api](../contracts/skysim-viewer-api.md) | `skysim/viewer.py` |
| Detector | Debug viewer | files `debug/*.npz` | `debug.dump_dir` | NumPy snapshot | — (local file, not a cross-service contract) | `detector/detection-service/detector/outputs/debug_dump.py`, `viewer/debug_viewer.py` |

## Unverified interfaces

- ~~Hub `/export` vs skysim scene loader~~ — resolved: same shape (`Scene.to_dict`, see [scene descriptor](../contracts/scene-descriptor-json.md)).
- Behaviour of existing hub subscriptions after `sync_restart` (likely left bound to stopped sources; see [mp4 sync restart](../flows/mp4-sync-restart.md)).
- Dashboard handlers for `detector_info` / `detection_update`: **absent**. These events are produced but nothing on the real dashboard consumes them.
- Error-response shapes of the hub and dashboard REST routes: not catalogued.
- Network reachability when services run in separate Compose projects (`127.0.0.1` vs `host.docker.internal` vs service names): depends on deployment and is Unknown.
