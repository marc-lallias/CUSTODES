---
type: index
status: current
confidence: verified
---
# Flow registry

Use flows to trace a single user-facing or system behavior across services, without duplicating every API schema.

Copy [_flow-template.md](_flow-template.md) and populate it from code. Add each verified flow to this table.

Source paths are repository-relative (layout of the 2026-11-01 reorganization: `services/camera-hub/`, `services/camera-node/`, `services/dashboard/`, `services/detector/`, `services/skysim/`, `services/hub-consumer/`); short names such as `registry.py` refer to the service folder named earlier in the same note.

| Flow | Trigger | Services involved | Contracts | Verified source |
|---|---|---|---|---|
| [Live frame streaming](live-frame-streaming.md) | Camera produces a frame; client subscribes | Node/skysim, hub, detector/consumer | [node protocol](../contracts/camera-node-protocol.md), [hub WS](../contracts/hub-websocket-api.md), [frame envelope](../contracts/camera-frame-envelope.md) | `services/camera-hub/sources/remote_source.py`, `services/camera-hub/hub_ws.py` |
| [Hub scenes to dashboard](hub-scenes-to-dashboard.md) | Dashboard start or any hub change | Hub, dashboard, browser | [hub WS](../contracts/hub-websocket-api.md), [browser Socket.IO](../contracts/dashboard-browser-socketio.md), [dashboard HTTP](../contracts/dashboard-http-api.md) | `services/dashboard/hub_client.py`, `app.py` |
| [Detection voxels to dashboard](detection-voxels-to-dashboard.md) | Frames from ≥ `hit_threshold` cameras | Hub, detector, dashboard, browser | [hub WS](../contracts/hub-websocket-api.md), [detector voxels](../contracts/detector-dashboard-socketio.md) | `services/detector/detector/hub_client.py`, `outputs/dashboard.py`, `services/dashboard/socket_events.py` |
| [Synchronised mp4 restart](mp4-sync-restart.md) | Console button, REST or WS `sync_restart` | Hub, WS clients | [hub REST](../contracts/hub-rest-api.md), [hub WS](../contracts/hub-websocket-api.md) | `services/camera-hub/registry.py:sync_restart` |
| [Camera pose update](camera-pose-update.md) | Node pose file edited | Node, hub, dashboard, detector | [node protocol](../contracts/camera-node-protocol.md), [hub WS](../contracts/hub-websocket-api.md) | `services/camera-hub/registry.py`, `services/camera-hub/sources/remote_source.py` |
