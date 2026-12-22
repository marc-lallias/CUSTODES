---
type: contract
status: current
confidence: verified
contract_id: camera-node-protocol
---
# Contract: Camera node protocol (hub ↔ node)

## Participants and intent

- Server (owner): [Camera node](../services/camera-node.md) `services/camera-node/pi_camera_node.py`; re-implemented by [skysim](../services/skysim.md) `services/skysim/skysim/node_server.py`.
- Client: [Camera hub](../services/camera-hub.md) `services/camera-hub/sources/remote_source.py` (`RemoteFrameSource`). Also `tools/yolo-viewer/yolo_ws_viewer.py` and `services/skysim/tools/hub_probe.py`.
- Purpose: receive frames, synchronise clocks, read and set the node's pose and capture settings.

## Transport and discovery

- WebSocket; one server per camera. The node listens on `PORT` (default 8000); skysim on the port of each camera's `url` in the scene (6000–6003 in `services/skysim/scenes/scene-1.json`; skysim uses only the port of each `url`, `services/skysim/skysim/scene.py:_port_of`).
- Addresses inside the root `compose.yaml` (project `custodes`): the hub reaches the mock nodes as `ws://pi-mock-1:8000` and `ws://pi-mock-2:8000` (host ports 8001, 8002) and skysim (profile `sim`) as `ws://skysim:6000` … `ws://skysim:6003`. `scene-1.json` lists `ws://127.0.0.1:6000`–`6003`, which only a hub running on the Docker host can use; in `compose.yaml` skysim and the hub share `infra/cameras/skysim-scene.json`, which lists `ws://skysim:600x`.
- The hub learns the address from the camera's `url` field (`kind: "remote"`), set via REST, WebSocket `add_camera`, or a descriptor.
- Authentication: none.

## Messages

From the `pi_camera_node.py` docstring and its dispatch (lines ~432–461):

| Direction                | Message                                                                                                                                                                           |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| node → client on connect | `{"op":"hello","role":"camera_node", ...device info..., "config":{...}}` (`pi_camera_node.py:389-390`; same in skysim)                                                            |
| client → node            | `{"op":"hello","role":"hub", ...}` (hub sends `camera_id`; may carry `fps`, `quality`)                                                                                            |
| client → node            | `{"op":"time_sync","t1":<epoch>}` → `{"op":"time_sync_reply","t1","t2","t3"}` (skysim also `monotonic`)                                                                           |
| client → node            | `{"op":"get_config"}` → `{"op":"config","gps_camera_position":[lat,lon,alt],"azimuth","elevation","fov_degrees","distance", ...}`                                                 |
| client → node            | `{"op":"set","fps","quality"}` → `{"op":"ok","fps","quality"}` (skysim clamps quality to 10..95)                                                                                  |
| client → node            | `{"op":"ping","t"}` → `{"op":"pong","t","device_time"}`                                                                                                                           |
| node → client            | binary frames, see [Camera frame envelope](camera-frame-envelope.md). The Pi node header also carries `channels` and `extra.node`, `extra.backend` (`pi_camera_node.py:~318-320`) |

## Lifecycle

- Per-client send queue on the node: `maxsize=2`, oldest dropped when full (`pi_camera_node.py:254, 323-332`). The node idles capture when nobody is subscribed unless `--always-capture`.
- Hub reconnects with exponential backoff 1 s → max 30 s (`remote_source.py` lines ~85–116), with `ping_interval=20`.
- Clock sync on connect and every `sync_interval` = 60 s; pose poll (`get_config`) every `config_interval` = 15 s (`RemoteFrameSource.__init__`). Offset `((t2-t1)+(t3-t4))/2`, keeping the minimum-RTT sample (`services/camera-hub/README.md`).
- skysim playing a [recorded scenario](../running/simulation-scenarios.md): `fps` and `quality` in `hello` and `set` are never obeyed, because the images already exist; the answer carries the values in use. While the video is still being generated, the node accepts connections and answers every message, but sends no frame yet.
- Node config file (`--config-file`, default `/data/camera.json`) is re-read on change; poses without GPS (`position` only) are ignored by the hub with a warning (`registry.py`).

## Verification

- Server: `services/camera-node/pi_camera_node.py`; `services/skysim/skysim/node_server.py`.
- Client: `services/camera-hub/sources/remote_source.py`.
- Tests: `tests/integration/test_reconnect.py` (hub `RemoteFrameSource` against the real node script; paths now resolved from the repository root, 12/12 passed on 2026-11-01); `services/skysim/tools/hub_probe.py`; `tests/smoke/compose-smoke.sh` (from the hub container: `hello` with `role` `camera_node` from `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000`, `ws://skysim:6000`, then frames from remote cameras added over REST).

## Related flows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Camera pose update](../flows/camera-pose-update.md)
