---
type: architecture
status: current
confidence: verified
---
# Component map

| Component | Responsibility | Runtime | Depends on | Service note | Verified source |
|---|---|---|---|---|---|
| Camera hub | Scenes, cameras, frame sources, timestamp correction, consumer WS API, REST, console, map rendering | Python 3.12, Flask + waitress (HTTP 8080), `websockets` (WS 8765); container `camera-hub` | Camera nodes / skysim (WS client), mp4 files, OSM tile server (optional) | [camera-hub](../services/camera-hub.md) | `camera_service/service/hub/app.py`, `hub/Dockerfile`, `camera_service/service/docker-compose.yml` |
| Camera node | Capture + timestamp + serve frames and pose | Python 3.11, `websockets` (port 8000); containers `pi-mock-1`, `pi-mock-2` | Camera hardware or mp4 | [camera-node](../services/camera-node.md) | `camera_service/service/pi/pi_camera_node.py`, `pi/Dockerfile` |
| Example consumer | Demo hub client | Python 3.12; container `camera-consumer` (profile `demo`) | Hub WS | [hub-consumer-example](../services/hub-consumer-example.md) | `camera_service/service/consumer/` |
| Dashboard | deck.gl map, hub import, MJPEG proxy, voxel layer | Python 3.11, Flask-SocketIO (port 5000); container `custo-web` | Hub WS + HTTP; detector pushes in; CDN assets in browser | [dashboard](../services/dashboard.md) | `dashboard_service/service/app.py`, `build/Dockerfile`, `build/docker-compose.yml` |
| Detector | Motion → rays → voxels; outputs | Python 3.12, asyncio; optional PyTorch; `network_mode: host`; no listener | Hub WS; dashboard Socket.IO | [detector](../services/detector.md) | `detector/detection-service/detector/`, `Dockerfile`, `docker-compose.yml` |
| Detector mock hub / mock dashboard | Stand-ins for detector demo and tests | `demo` build target, compose profile `demo` | — | [detector](../services/detector.md) | `detector/detection-service/tools/mock_hub/run.py`, `tools/mock_dashboard.py` |
| skysim | Simulated camera nodes + ground-truth viewer | Ubuntu 24.04, Mesa EGL, aiohttp (8090), WS 6000–6003; container `skysim` | Hub-exported scene file | [skysim](../services/skysim.md) | `simulator/skysim/skysim/__main__.py`, `Dockerfile`, `docker-compose.yml` |
| YOLO viewer (dev tool) | Watch/capture one node's stream, optional YOLO | local Python script | Camera node WS | — | `camera_service/service/yolo-viewer/yolo_ws_viewer.py` |
| Geometry library / notebooks (not a service) | Scene/camera geometry, visualisation experiments | local Python / Jupyter | — | — | `detection_service/src/`, `notebook/`, `demo/` |

## Dependency kinds

- **Application (runtime)**: the hub depends on nodes, skysim and mp4 files; the dashboard and the detector depend on the hub; the detector pushes to the dashboard.
- **Optional / external**: tile servers, GeoServer WMS, DEM tiles, CDN assets.
- **Development only**: skysim, the example consumer, the detector's mock hub and mock dashboard, the YOLO viewer, notebooks.

The hub's map renderer can optionally import a project `src` package (`hub/src_shim.py`, `mapview.py`). The camera compose file has a commented-out mount `../your-project/src:/app/src:ro`.

Copied modules between services are listed in [Duplicated code](code-copies.md).

Links: [System overview](system-overview.md) · [Interface inventory](interface-inventory.md) · [Duplicated code](code-copies.md) · [Service registry](../services/README.md).
