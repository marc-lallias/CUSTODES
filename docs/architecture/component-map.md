---
type: architecture
status: current
confidence: verified
---
# Component map

All runtime components are services of the single Compose project in the root `compose.yaml` (project `custodes`). The "Runtime" column gives the Compose service name, the container name and the profile, as resolved with `docker compose config`.

| Component | Responsibility | Runtime | Depends on | Service note | Verified source |
|---|---|---|---|---|---|
| Camera hub | Scenes, cameras, frame sources, timestamp correction, consumer WS API, REST, console, map rendering | Python 3.12, Flask + waitress (HTTP 8080), `websockets` (WS 8765); service `hub`, container `camera-hub`, image `camera-hub:latest`; health check `curl /api/health` | Camera nodes / skysim (WS client), mp4 files in `infra/cameras/source_mp4`, volume `hub-state`, OSM tile server (optional) | [camera-hub](../services/camera-hub.md) | `services/camera-hub/app.py`, `services/camera-hub/Dockerfile`, `compose.yaml` (`hub`) |
| Camera node | Capture + timestamp + serve frames and pose | Python 3.11, `websockets` (port 8000); services/containers `pi-mock-1` (host 8001), `pi-mock-2` (host 8002), image `camera-node:latest` | Camera hardware or mp4 (`infra/cameras/source_mp4/camera_2.mp4`, `camera_3.mp4`), pose file `pose_mock_*.json` | [camera-node](../services/camera-node.md) | `services/camera-node/pi_camera_node.py`, `services/camera-node/Dockerfile`, `compose.yaml` (`pi-mock-1`, `pi-mock-2`) |
| Example consumer | Demo hub client | Python 3.12; service `consumer`, container `camera-consumer`, image `hub-consumer:latest`, profile `demo` | Hub WS (no reconnect in code; Docker restart policy) | [hub-consumer-example](../services/hub-consumer-example.md) | `services/hub-consumer/consumer.py`, `services/hub-consumer/Dockerfile`, `services/hub-consumer/requirements.txt` |
| Dashboard | deck.gl map, hub import, MJPEG proxy, voxel layer | Python 3.11, Flask-SocketIO (port 5000); service `dashboard`, container `custo-web`, image `custo-web:latest` | Hub WS + HTTP (`ws://hub:8765`, `http://hub:8080`); detector pushes in; CDN assets in browser | [dashboard](../services/dashboard.md) | `services/dashboard/app.py`, `services/dashboard/Dockerfile`, `compose.yaml` (`dashboard`) |
| Detector | Motion → rays → voxels; outputs | Python 3.12, asyncio; optional PyTorch (build arg `TORCH`); service `detector`, image `detector:latest`, build target `runtime`; on the project network; no listener | Hub WS (`ws://hub:8765`); dashboard Socket.IO (`http://dashboard:5000`) | [detector](../services/detector.md) | `services/detector/detector/`, `services/detector/Dockerfile`, `services/detector/config.yaml`, `compose.yaml` (`detector`) |
| Detector mock hub / mock dashboard | Stand-ins for detector demo and tests | Build target `demo`, image `detector-demo:latest`; services `mock-hub`, `mock-dashboard` (host 5001) and `detector-demo`, profile `detector-demo` | — (`detector-demo` depends on both) | [detector](../services/detector.md) | `services/detector/tools/mock_hub/run.py`, `services/detector/tools/mock_dashboard.py`, `compose.yaml` |
| skysim | Simulated camera nodes + ground-truth viewer | Ubuntu 24.04, Mesa EGL, aiohttp (8090), WS 6000–6003; service/container `skysim`, image `skysim:latest`, profile `sim`; health check `GET /api/state` | Hub-exported scene file (`services/skysim/scenes/`) | [skysim](../services/skysim.md) | `services/skysim/skysim/__main__.py`, `services/skysim/Dockerfile`, `compose.yaml` (`skysim`) |
| YOLO viewer (dev tool) | Watch/capture one node's stream, optional YOLO | local Python script | Camera node WS | — | `tools/yolo-viewer/yolo_ws_viewer.py`, `tools/yolo-viewer/run-yolo.sh` |
| Geometry library / notebooks (not a service) | Scene/camera geometry, visualisation experiments | local Python / Jupyter (`scripts/start-jupyter-notebook.sh`, port 8888) | — | — | `research/detection_service/src/`, `research/notebook/`, `research/demo/` |
| Shared camera data (not a service) | Camera descriptor and test recordings | bind-mounted read only into the hub (`/data/cameras`) and, one file each, into the mock nodes | — | — | `infra/cameras/cameras.json`, `infra/cameras/source_mp4/` |

## Dependency kinds

- **Application (runtime)**: the hub depends on nodes, skysim and mp4 files. The dashboard and the detector depend on the hub. The detector pushes to the dashboard. In Compose, only `dashboard → hub`, `detector → hub`, `consumer → hub` and `detector-demo → mock-hub, mock-dashboard` are declared, all with `condition: service_started`. That orders container start and does not wait for readiness. Retry and recovery for each link are in [Startup dependencies](startup-dependencies.md).
- **Optional / external**: tile servers, GeoServer WMS, DEM tiles, CDN assets.
- **Development only**: skysim, the example consumer, the detector's mock hub and mock dashboard, the YOLO viewer, notebooks.

The hub's map renderer can optionally import a project `src` package (`services/camera-hub/src_shim.py`, `mapview.py`). Both `compose.yaml` (`hub.volumes`) and `compose.dev.yaml` carry a commented-out mount `./research/detection_service/src:/app/src:ro` for it. The old camera compose file had `../your-project/src:/app/src:ro` instead.

Copied modules between services are listed in [Duplicated code](code-copies.md). Where every file came from in the 2026-11 reorganization: [Reorganization report](reorganization-report.md).

Links: [System overview](system-overview.md) · [Startup dependencies](startup-dependencies.md) · [Interface inventory](interface-inventory.md) · [Duplicated code](code-copies.md) · [Service registry](../services/README.md) · [Docker Compose architecture](../operations/docker-compose-architecture.md) · [Dockerfiles](../operations/dockerfiles.md).
