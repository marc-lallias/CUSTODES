---
type: index
status: current
confidence: verified
---
# Service registry

Create one note per *logical* service (not necessarily one folder). Start with [_service-template.md](_service-template.md), copy it to a service-specific filename, and link it here.

Since the 2026-11-01 reorganization every service lives under `services/` and runs from the single root `compose.yaml` (project `custodes`, network `custodes_default`). See [Reorganization report](../architecture/reorganization-report.md).

| Service | Owner / purpose | Important interfaces | Verified source | Compose service (profile) |
|---|---|---|---|---|
| [Camera hub](camera-hub.md) | Scenes, cameras, timestamped frame distribution; source of truth for poses | [Hub WebSocket API](../contracts/hub-websocket-api.md), [Hub REST API](../contracts/hub-rest-api.md) | `services/camera-hub/` | `hub` (default) |
| [Camera node](camera-node.md) | Raspberry Pi capture (or mp4 mock) serving frames + pose | [Camera node protocol](../contracts/camera-node-protocol.md) | `services/camera-node/pi_camera_node.py` | `pi-mock-1`, `pi-mock-2` (default) |
| [Dashboard](dashboard.md) | deck.gl web map, hub import, MJPEG proxy, live voxels | [Browser Socket.IO](../contracts/dashboard-browser-socketio.md), [HTTP API](../contracts/dashboard-http-api.md) | `services/dashboard/` | `dashboard` (default) |
| [Detector](detector.md) | Multi-camera ray/voxel detection of flying objects | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `services/detector/detector/` | `detector` (default); `mock-hub`, `mock-dashboard`, `detector-demo` (`detector-demo`) |
| [skysim](skysim.md) *(dev/test)* | Simulated camera nodes + ground-truth viewer | [Camera node protocol](../contracts/camera-node-protocol.md), [viewer API](../contracts/skysim-viewer-api.md) | `services/skysim/skysim/` | `skysim` (`sim`) |
| [Example hub consumer](hub-consumer-example.md) *(demo)* | Reference hub client saving frames | [Hub WebSocket API](../contracts/hub-websocket-api.md) | `services/hub-consumer/consumer.py` | `consumer` (`demo`) |

Not services: `research/detection_service/` (older geometry library), `research/notebook/`, `research/demo/`, `research/markedown/`, `research/read_me/` (research code and notes), `tools/yolo-viewer/` (dev tool), `tests/integration/` and `tests/smoke/` (test harnesses), `archive/` (delivery zips, nothing references them), `infra/` (camera descriptors and sample mp4s, Compose overlay) — see [System overview](../architecture/system-overview.md).

Service notes link to relevant [contracts](../contracts/README.md), [flows](../flows/README.md), and [operations](../operations/README.md). Docker-specific detail for every service: [Dockerfiles](../operations/dockerfiles.md), [Startup scenarios](../operations/startup-scenarios.md), [Docker commands](../operations/docker-commands.md).
