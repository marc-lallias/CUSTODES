---
type: service
status: current
confidence: verified
service_id: skysim
---
# Service: skysim (simulated sky cameras)

## Responsibility

Stands in for real camera nodes. Reads a scene exported by the hub, renders what each camera would see in a 3-D world (ground, sky, landmarks, random flying objects), and serves each camera on its own WebSocket with the [camera node protocol](../contracts/camera-node-protocol.md). A web viewer shows ground truth. Development and test tool, not production.

## Implementation locations

- Source: `simulator/skysim/skysim/` — `__main__.py` (startup, aiohttp viewer site), `node_server.py` (`SimNode`, one WS server per camera), `viewer.py` (`make_app`), `renderer.py` (`Engine`), `scene.py` (`load_scene`), `world.py`, `objects.py`, `camera_model.py`, `geodesy.py`, `postproc.py`, `textures.py`, `config.py`, `web/index.html`.
- Config: `simulator/skysim/config/sim_config.yaml` (scene path, network, cameras, objects, image, world, truth). Some sections are applied live (`LIVE_SECTIONS` in `config.py`).
- Scene: `simulator/skysim/scenes/scene-1.json` (identical to `simulator/scene-1.json`).
- Entry point: `python -m skysim --config /app/config/sim_config.yaml`.
- Dockerfile: `simulator/skysim/Dockerfile` (ubuntu:24.04, Mesa EGL headless).
- Compose: `simulator/skysim/docker-compose.yml`, service/container `skysim`.
- Tools: `tools/hub_probe.py` (connects like the hub, checks headers/fps), `tools/check_accuracy.py`.

## Runtime

- Ports: `6000-6003` (camera WebSockets; port parsed from each camera's `url`, `skysim/scene.py:141-146`), `8090` (viewer, `network.viewer_port`). Compose publishes both ranges.
- Health check: Dockerfile polls `http://127.0.0.1:8090/api/state`.
- Volumes: `./config:/app/config`, `./scenes:/app/scenes`, `./output:/app/output` (stateful output: truth log, probe output).
- Env: `LOG_LEVEL`; optional `LP_NUM_THREADS`.
- Truth log: `truth.log_file` in `sim_config.yaml` (default `null`; e.g. `/app/output/truth.jsonl`).

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| In (server) | [Camera hub](camera-hub.md) | [Camera node protocol](../contracts/camera-node-protocol.md) | `skysim/node_server.py` docstring |
| In (HTTP/WS) | Browser | [skysim viewer API](../contracts/skysim-viewer-api.md) | `skysim/viewer.py:150-160` |
| In (file) | Hub scene export | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) (hub export variant) | `scenes/scene-1.json`, `skysim/scene.py` |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md) (as a node substitute)

## Testing and change impact

- `tools/hub_probe.py --scene scenes/scene-1.json --seconds 5` (from the README). The detector has `tools/skysim_check.py`.
- Must track any change to `pi_camera_node.py`'s protocol.

## Unknowns / evidence

- Scene URLs are `ws://127.0.0.1:600x`. A hub running in its compose bridge network cannot reach those on its own loopback; how hub and skysim are meant to run together (both on the host? `network_mode`?) is Unknown.
- The scene file has the shape of the hub's `GET /api/scenes/<id>/export` (`Scene.to_dict`): top-level keys match, cameras are a uid-keyed object. Whether `scene-1.json` was literally downloaded from that route is not provable from the repo.
