---
type: flow
status: current
confidence: verified
flow_id: camera-pose-update
---
# Flow: Camera pose update from a node

## Trigger and goal

A node's pose file changes (in the root `compose.yaml`: edit `services/camera-node/pose_mock_1.json`, bind-mounted read-only into `pi-mock-1` as `/data/camera.json`, while running). Goal: the hub and every downstream map follow the new position or aim without a restart.

## Sequence

1. The [camera node](../services/camera-node.md) re-reads `--config-file` (`/data/camera.json`) when it changes on disk.
2. The hub's `RemoteFrameSource` polls `{"op":"get_config"}` every 15 s (`config_interval`) and also on connect ([Camera node protocol](../contracts/camera-node-protocol.md)).
3. `CameraRegistry` converts the reported config into a pose. A pose with GPS (`gps_camera_position`, or descriptor `coords.origin`) is applied; `center` becomes `look_at_offset`. A config with only `position` (local ENU) is ignored with a one-time warning.
4. `store.apply_node_pose(uid, pose)`; if it changed: `store.save()` (persists to `scenes.json`) and `notify("camera_pose", camera_id=uid)`.
5. Downstream: the [dashboard](../services/dashboard.md) re-lists and redraws ([Hub scenes to dashboard](hub-scenes-to-dashboard.md)); the [detector](../services/detector.md) re-lists and updates its camera geometry.

## Failure and recovery

- An unchanged reading is not written back, so manually placed cameras are not overwritten on every poll (`services/camera-hub/README.md`; `apply_node_pose` returns `changed`).
- A `StoreError` on apply is swallowed (`registry.py`).

## Verification

- Source: `services/camera-node/pi_camera_node.py` (`get_config` handler), `services/camera-hub/sources/remote_source.py:139-143`, `services/camera-hub/registry.py` (~lines 250–293), `services/camera-hub/store.py:apply_node_pose`.
- Manual check: edit a mounted pose file and watch `registry_event` `camera_pose` on the hub WebSocket.

## Impact of a change

Node config field names (`gps_camera_position`, `azimuth`, `elevation`, `fov_degrees`, `distance`) are shared by `services/camera-node/pi_camera_node.py`, `services/skysim/skysim/node_server.py`, `services/camera-hub/registry.py` and the descriptor files in `infra/cameras/`.
