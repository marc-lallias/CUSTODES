---
type: architecture
status: current
confidence: verified
---
# Interface inventory

Each edge links to one [contract note](../contracts/README.md). Addresses are the code defaults; how they are overridden is shown in the "Discovery" column. Paths in "Verified in" are repository-relative (layout of the 2026-11-01 reorganization).

| Producer / owner | Consumer | Protocol / address | Discovery | Payload/schema | Contract | Verified in |
|---|---|---|---|---|---|---|
| Camera node, skysim | Camera hub (`RemoteFrameSource`) | WebSocket, node `PORT` 8000; skysim 6000–6003 | camera `url` in hub store | JSON control + binary frames | [camera-node-protocol](../contracts/camera-node-protocol.md) | `services/camera-node/pi_camera_node.py`, `services/camera-hub/sources/remote_source.py`, `services/skysim/skysim/node_server.py` |
| Camera hub | Dashboard, detector, consumer.py, hub console | WebSocket `ws://<host>:8765` | `HUB_WS_URL`; `hub.url`/`HUB_URL`; `--url`/`HUB_URL`; console `wsUrl()` | JSON ops, `registry_event` | [hub-websocket-api](../contracts/hub-websocket-api.md) | `services/camera-hub/hub_ws.py` |
| Camera hub (also nodes) | WS subscribers | binary WS message | — | length + JSON header + JPEG | [camera-frame-envelope](../contracts/camera-frame-envelope.md) | `services/camera-hub/protocol.py` |
| Camera hub | Hub console, dashboard proxy, healthcheck | HTTP `:8080` `/api/...` | `HUB_HTTP_URL` (dashboard) | JSON, JPEG, MJPEG, PNG | [hub-rest-api](../contracts/hub-rest-api.md) | `services/camera-hub/web.py` |
| Detector, `send_voxels.py` | Dashboard | Socket.IO `http://<host>:5000` | `outputs[].url` / `DASHBOARD_URL` | `voxel_update`, `clear_voxels`, `detector_info`, `detection_update` | [detector-dashboard-socketio](../contracts/detector-dashboard-socketio.md) | `services/detector/detector/outputs/dashboard.py`, `services/dashboard/socket_events.py` |
| Dashboard | Browser | Socket.IO, same origin | `io()` | LayerSpecs, scene snapshots | [dashboard-browser-socketio](../contracts/dashboard-browser-socketio.md) | `services/dashboard/socket_events.py`, `services/dashboard/static/js/dashboard.js` |
| Dashboard | Browser | HTTP `:5000` | — | JSON, proxied MJPEG/JPEG, video files | [dashboard-http-api](../contracts/dashboard-http-api.md) | `services/dashboard/app.py` |
| Camera hub (owner), operators | Hub importer, dashboard `default_load/`, skysim, nodes | JSON files | `CAMERAS_DIR`, `default_load/`, `sim_config.yaml` `scene:` | scene descriptor | [scene-descriptor-json](../contracts/scene-descriptor-json.md) | `infra/cameras/cameras.json`, `services/camera-hub/store.py`, `services/dashboard/scene_json_source.py`, `services/skysim/skysim/scene.py` |
| skysim | Browser, healthcheck | HTTP/WS `:8090` | `network.viewer_port` | JSON, JPEG, MJPEG | [skysim-viewer-api](../contracts/skysim-viewer-api.md) | `services/skysim/skysim/viewer.py` |
| Detector | Debug viewer | files `debug/*.npz` | `debug.dump_dir` | NumPy snapshot | — (local file, not a cross-service contract) | `services/detector/detector/outputs/debug_dump.py`, `services/detector/viewer/debug_viewer.py` |

## Addresses inside the root Compose project

All services run in one Compose project, `custodes` (`compose.yaml`, `name: custodes`), on its default network, and address each other by **service name**. Values resolved with `docker compose --profile '*' config` on 2026-11-01, no `.env` present:

| Edge | Address in `compose.yaml` | Set by |
|---|---|---|
| dashboard → hub (WS / HTTP) | `ws://hub:8765` / `http://hub:8080` | `HUB_WS_URL`, `HUB_HTTP_URL` (service `dashboard`) |
| detector → hub | `ws://hub:8765` | `HUB_URL` (service `detector`) |
| detector → dashboard | `http://dashboard:5000` | `DASHBOARD_URL` (service `detector`) |
| consumer → hub (profile `demo`) | `ws://hub:8765` | `HUB_URL` (service `consumer`) |
| hub → mock nodes | `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000` | camera `url` in the hub store, added over REST or WS (`infra/cameras/cameras.json` defines only the `file` cameras `zenith` and `north_east`) |
| hub → skysim (profile `sim`) | `ws://skysim:6000` … `ws://skysim:6003` | camera `url` in the hub store, added the same way |
| detector-demo → stand-ins (profile `detector-demo`) | `ws://mock-hub:8765`, `http://mock-dashboard:5000` | `HUB_URL`, `DASHBOARD_URL` (service `detector-demo`) |

A peer running on the Docker host instead of in Compose is reached as `host.docker.internal` (`extra_hosts: host.docker.internal:host-gateway` on `dashboard` and `detector`), for example `HUB_URL=ws://host.docker.internal:8765` with `docker compose up --no-deps detector`. The hub-to-node, dashboard-to-hub, detector-to-hub, detector-to-dashboard and consumer-to-hub edges were exercised by `tests/smoke/compose-smoke.sh` in an isolated copy of the stack. More: [Docker Compose architecture](../operations/docker-compose-architecture.md).

## Unverified interfaces

- ~~Hub `/export` vs skysim scene loader~~ — resolved: same shape (`Scene.to_dict`, see [scene descriptor](../contracts/scene-descriptor-json.md)).
- Behaviour of existing hub subscriptions after `sync_restart` (likely left bound to stopped sources; see [mp4 sync restart](../flows/mp4-sync-restart.md)).
- Dashboard handlers for `detector_info` / `detection_update`: **absent**. These events are produced but nothing on the real dashboard consumes them.
- Error-response shapes of the hub and dashboard REST routes: not catalogued.
- ~~Network reachability when services run in separate Compose projects~~ — resolved for the root `compose.yaml`: one project, service names (table above). Still open: `services/skysim/scenes/scene-1.json` lists `ws://127.0.0.1:6000`–`6003`, which only a hub on the Docker host can use (a hub in Compose needs `ws://skysim:600x`); real Raspberry Pi nodes on other machines and the real stack on host ports with the existing hub-state volume were not run (Unknown / needs verification).
