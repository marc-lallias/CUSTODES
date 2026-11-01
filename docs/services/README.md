---
type: index
status: current
confidence: verified
---
# Service registry

Create one note per *logical* service (not necessarily one folder). Start with [_service-template.md](_service-template.md), copy it to a service-specific filename, and link it here.

| Service | Owner / purpose | Important interfaces | Verified source |
|---|---|---|---|
| [Camera hub](camera-hub.md) | Scenes, cameras, timestamped frame distribution; source of truth for poses | [Hub WebSocket API](../contracts/hub-websocket-api.md), [Hub REST API](../contracts/hub-rest-api.md) | `camera_service/service/hub/` |
| [Camera node](camera-node.md) | Raspberry Pi capture (or mp4 mock) serving frames + pose | [Camera node protocol](../contracts/camera-node-protocol.md) | `camera_service/service/pi/pi_camera_node.py` |
| [Dashboard](dashboard.md) | deck.gl web map, hub import, MJPEG proxy, live voxels | [Browser Socket.IO](../contracts/dashboard-browser-socketio.md), [HTTP API](../contracts/dashboard-http-api.md) | `dashboard_service/service/` |
| [Detector](detector.md) | Multi-camera ray/voxel detection of flying objects | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `detector/detection-service/detector/` |
| [skysim](skysim.md) *(dev/test)* | Simulated camera nodes + ground-truth viewer | [Camera node protocol](../contracts/camera-node-protocol.md), [viewer API](../contracts/skysim-viewer-api.md) | `simulator/skysim/skysim/` |
| [Example hub consumer](hub-consumer-example.md) *(demo)* | Reference hub client saving frames | [Hub WebSocket API](../contracts/hub-websocket-api.md) | `camera_service/service/consumer/consumer.py` |

Not services: `detection_service/` (older geometry library), `notebook/`, `demo/`, `camera_service/service/yolo-viewer/` (dev tool) — see [System overview](../architecture/system-overview.md).

Service notes link to relevant [contracts](../contracts/README.md), [flows](../flows/README.md), and [operations](../operations/README.md).
