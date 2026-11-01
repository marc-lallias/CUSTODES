---
type: index
status: current
confidence: verified
---
# Contract registry

A contract is an explicitly documented interface between a producer and consumer, such as HTTP endpoints, WebSocket events, message schemas, or shared file formats.

Copy [_contract-template.md](_contract-template.md) for each verified interface and add a link below.

| Contract | Producer | Consumer | Protocol | Implementation evidence |
|---|---|---|---|---|
| [Hub WebSocket API](hub-websocket-api.md) | Camera hub | Dashboard, detector, consumer, hub console | WebSocket JSON :8765 | `camera_service/service/hub/hub_ws.py` |
| [Camera frame envelope](camera-frame-envelope.md) | Hub, nodes, skysim | Hub, detector, consumer | WebSocket binary | `camera_service/service/hub/protocol.py` |
| [Camera node protocol](camera-node-protocol.md) | Camera node, skysim | Camera hub | WebSocket :8000 / :6000–6003 | `pi/pi_camera_node.py`, `hub/sources/remote_source.py` |
| [Hub REST API](hub-rest-api.md) | Camera hub | Hub console, dashboard proxy | HTTP :8080 | `camera_service/service/hub/web.py` |
| [Detector → dashboard voxels](detector-dashboard-socketio.md) | Detector | Dashboard | Socket.IO :5000 | `detector/detection-service/detector/outputs/dashboard.py`, `socket_events.py` |
| [Dashboard browser Socket.IO](dashboard-browser-socketio.md) | Dashboard | Browser | Socket.IO :5000 | `dashboard_service/service/socket_events.py` |
| [Dashboard HTTP API](dashboard-http-api.md) | Dashboard | Browser | HTTP :5000 | `dashboard_service/service/app.py` |
| [Scene descriptor JSON](scene-descriptor-json.md) *(inferred)* | Camera hub | Hub importer, dashboard, skysim, nodes | JSON files | `cameras/cameras.json`, `hub/store.py` |
| [skysim viewer API](skysim-viewer-api.md) | skysim | Browser | HTTP/WS :8090 | `simulator/skysim/skysim/viewer.py` |

Prefer linking real OpenAPI / AsyncAPI / JSON Schema files where these exist; do not invent formal schemas from an incomplete code inspection. No OpenAPI/AsyncAPI/JSON Schema files exist in the repository today.
