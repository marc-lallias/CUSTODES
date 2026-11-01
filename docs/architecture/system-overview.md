---
type: architecture
status: current
confidence: verified
---
# System overview

## Purpose

CUSTODES watches airspace with several ground cameras. The cameras are grouped into **scenes** (GPS-anchored cubes of space). Their frames are time-stamped precisely and fused to find flying objects in 3-D, which are then shown on a web map. Sources: `camera_service/README.md`, `dashboard_service/service/README.md`, `detector/detection-service/README.md`, `simulator/skysim/README.md`.

## System boundary

- **In-scope runtime services** (verified; one note each in [services](../services/README.md)):
  - [Camera hub](../services/camera-hub.md): scenes, cameras, timestamped frame distribution.
  - [Camera node](../services/camera-node.md): Raspberry Pi capture (or an mp4 mock).
  - [Dashboard](../services/dashboard.md): deck.gl web map.
  - [Detector](../services/detector.md): multi-camera ray/voxel detection.
- **Development / test services:** [skysim](../services/skysim.md) (simulated cameras), [example hub consumer](../services/hub-consumer-example.md), and the detector's stand-ins `tools/mock_hub` and `tools/mock_dashboard.py`.
- **Not services** (libraries, notebooks, scripts): `detection_service/` (older geometry library: `src/camera.py`, `scene.py`, `geometry.py`, …; `run.sh` runs a demo module), `notebook/` (Jupyter, `start-jupyter-notebook.sh` on port 8888), `demo/`, `camera_service/service/yolo-viewer/` (dev viewer for a node), `markedown/`, `read_me/`.
- **External dependencies:**
  - OSM-compatible tile servers (hub, `mapview.py`).
  - From the browser: unpkg (MapLibre, deck.gl) and Google Fonts (dashboard `templates/index.html`).
  - Defaults for a public GeoServer WMS and AWS terrarium DEM tiles (dashboard `config.py`).
- **User entry points:**
  - Hub console: `http://<host>:8080`.
  - Dashboard: `http://<host>:5000`.
  - skysim viewer: `http://<host>:8090`.

## Design overview

```mermaid
flowchart LR
  subgraph Cameras
    N[Camera node<br/>pi_camera_node.py :8000]
    S[skysim<br/>:6000-6003]
    F[(mp4 files)]
  end
  H[Camera hub<br/>HTTP :8080 / WS :8765]
  D[Dashboard<br/>:5000 HTTP + Socket.IO]
  X[Detector<br/>no listener]
  C[consumer.py]
  B[Browser]
  N -- WS node protocol --> H
  S -- WS node protocol --> H
  F -- FileFrameSource --> H
  H -- WS list / registry_event --> D
  H -- WS subscribe + binary frames --> X
  H -- WS frames --> C
  X -- Socket.IO voxel_update --> D
  D -- MJPEG proxy over HTTP --> H
  B -- Socket.IO / HTTP --> D
  B -- HTTP / WS telemetry --> H
```

Key properties, all verified in code:

- **The hub is the source of truth** for scenes and camera poses, persisted to `STATE_DIR/scenes.json`. The dashboard and the detector both re-read it with `list` whenever a `registry_event` arrives.
- **The hub is a WebSocket client** of each node, and a WebSocket server for everything downstream.
- **One binary message per frame**: a 4-byte length, then a JSON header, then the JPEG. The header carries a corrected real-life `ts` ([frame envelope](../contracts/camera-frame-envelope.md)).
- **The detector only makes outgoing connections**: to the hub over WebSocket and to the dashboard over Socket.IO.
- **There is no shared orchestration.** Each service has its own Compose project; see [Docker and runtime](../operations/docker-runtime.md).

## Primary journeys

See the [Flow registry](../flows/README.md):
- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update](../flows/camera-pose-update.md)

## Evidence and gaps

- **Evidence:** the startup code for each service (`hub/app.py`, `dashboard_service/service/app.py`, `detector/detection-service/detector/__main__.py`, `skysim/__main__.py`, `pi/pi_camera_node.py`), the Compose files and the Dockerfiles listed in [Docker and runtime](../operations/docker-runtime.md).
- **Open questions:** see [Documentation audit findings](../tasks/documentation-audit-findings.md). The main ones:
  - What the canonical multi-service network topology is.
  - Whether the duplicate hub modules are dead code.
  - Whether the dashboard should handle `detector_info`.
