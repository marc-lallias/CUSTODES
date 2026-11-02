---
type: architecture
status: current
confidence: verified
---
# System overview

## Purpose

CUSTODES watches airspace with several ground cameras. The cameras are grouped into **scenes** (GPS-anchored cubes of space). Their frames are time-stamped precisely and fused to find flying objects in 3-D, which are then shown on a web map. Sources: `services/camera-hub/README.md`, `services/dashboard/README.md`, `services/detector/README.md`, `services/skysim/README.md`, root `README.md`.

## System boundary

- **In-scope runtime services** (verified; one note each in [services](../services/README.md)):
  - [Camera hub](../services/camera-hub.md) (`services/camera-hub/`): scenes, cameras, timestamped frame distribution.
  - [Camera node](../services/camera-node.md) (`services/camera-node/`): Raspberry Pi capture (or an mp4 mock).
  - [Dashboard](../services/dashboard.md) (`services/dashboard/`): deck.gl web map.
  - [Detector](../services/detector.md) (`services/detector/`): multi-camera ray/voxel detection.
- **Development / test services:** [skysim](../services/skysim.md) (`services/skysim/`, simulated cameras), [example hub consumer](../services/hub-consumer-example.md) (`services/hub-consumer/`), and the detector's stand-ins `services/detector/tools/mock_hub/` and `services/detector/tools/mock_dashboard.py`.
- **Shared runtime data:** `infra/cameras/` holds the camera descriptor `cameras.json` and `source_mp4/camera_0..3.mp4`. The hub mounts it read only. The two mock nodes each mount one mp4 from it.
- **Not services** (libraries, notebooks, scripts):
  - `research/detection_service/`: older geometry library (`src/camera.py`, `scene.py`, `geometry.py`, …); `run.sh` runs a demo module.
  - `research/notebook/`: Jupyter notebooks. `scripts/start-jupyter-notebook.sh` serves the repo root on port 8888.
  - `research/demo/`, `research/markedown/`, `research/read_me/`.
  - `tools/yolo-viewer/`: dev viewer for one node.
  - `archive/`: delivery zips and a duplicate scene; nothing references them.
- **External dependencies:**
  - OSM-compatible tile servers (hub, `services/camera-hub/mapview.py`).
  - From the browser, dashboard page: unpkg (MapLibre, deck.gl), `cdn.socket.io` (Socket.IO client), Google Fonts (`services/dashboard/templates/index.html`) and the Carto base-map style (`static/js/dashboard.js`).
  - From the browser, hub console: unpkg (Leaflet) (`services/camera-hub/templates/dashboard.html`).
  - Defaults for a public GeoServer WMS and AWS terrarium DEM tiles (`services/dashboard/config.py`).
  - What happens when any of these is missing: [Startup dependencies](startup-dependencies.md).
- **User entry points** (host ports from `compose.yaml`):
  - Hub console: `http://<host>:8080` (websocket API on 8765).
  - Dashboard: `http://<host>:5000`.
  - skysim viewer: `http://<host>:8090` (profile `sim`).
  - Detector demo stand-in dashboard: `http://<host>:5001` (profile `detector-demo`, `MOCK_DASHBOARD_PORT`).

## Design overview

Since the 2026-11 reorganization, the whole application is **one Compose project**, `custodes`, defined in the root `compose.yaml`. All containers share the network `custodes_default` and address each other by service name. Profiles add the optional parts. Arrows point from the side that opens the connection.

```mermaid
flowchart LR
  subgraph custodes["compose project custodes (compose.yaml) · network custodes_default"]
    subgraph def["default (no profile)"]
      H["hub<br/>HTTP :8080 · WS :8765"]
      P1["pi-mock-1<br/>:8000 → host 8001"]
      P2["pi-mock-2<br/>:8000 → host 8002"]
      D["dashboard (custo-web)<br/>:5000"]
      X["detector<br/>no listener"]
    end
    subgraph sim["profile sim"]
      S["skysim<br/>WS :6000-6003 · HTTP :8090"]
    end
    subgraph demo["profile demo"]
      C["consumer<br/>consumer.py"]
    end
    subgraph ddemo["profile detector-demo"]
      MH["mock-hub"]
      MD["mock-dashboard<br/>→ host 5001"]
      DD["detector-demo"]
    end
  end
  F[("infra/cameras<br/>cameras.json + source_mp4")]
  V[("volume hub-state<br/>= camera-hub_hub-state")]
  PI["real Raspberry Pi<br/>camera node :8000"]
  B[Browser]
  H -- "WS node protocol<br/>ws://pi-mock-1:8000" --> P1
  H -- "WS node protocol<br/>ws://pi-mock-2:8000" --> P2
  H -. "WS node protocol<br/>ws://skysim:600x" .-> S
  H -. "WS node protocol (LAN)" .-> PI
  F -- "bind mount ro · FileFrameSource" --> H
  V --- H
  D -- "WS list / registry_event<br/>ws://hub:8765" --> H
  D -- "MJPEG proxy over HTTP<br/>http://hub:8080" --> H
  X -- "WS subscribe + binary frames<br/>ws://hub:8765" --> H
  X -- "Socket.IO voxel_update<br/>http://dashboard:5000" --> D
  C -- "WS frames" --> H
  DD -- "WS" --> MH
  DD -- "Socket.IO" --> MD
  B -- "Socket.IO / HTTP :5000" --> D
  B -- "HTTP :8080 / WS :8765 telemetry" --> H
  B -. "HTTP :8090" .-> S
```

The remote-camera edges (hub → pi-mock-1/2, skysim, a real Pi) exist only when the hub has a remote camera with that URL in its state. The committed `infra/cameras/cameras.json` defines file cameras only.

Before the reorganization there were four separate Compose projects joined through host ports. The detector ran with `network_mode: host`. That layout is kept as history in [Service dependency map (before the reorganization)](service-dependency-map.md). The reasons for the change are in [ADR 0001](../decisions/0001-single-root-compose-project.md).

Key properties, all verified in code:

- **The hub is the source of truth** for scenes and camera poses, persisted to `STATE_DIR/scenes.json` (in Compose: the named volume `hub-state`, which resolves to the existing `camera-hub_hub-state`). The dashboard and the detector both re-read it with `list` whenever a `registry_event` arrives.
- **The hub is a WebSocket client** of each node, and a WebSocket server for everything downstream.
- **One binary message per frame**: a 4-byte length, then a JSON header, then the JPEG. The header carries a corrected real-life `ts` ([frame envelope](../contracts/camera-frame-envelope.md)).
- **The detector only makes outgoing connections**: to the hub over WebSocket and to the dashboard over Socket.IO. It now runs on the project network (`ws://hub:8765`, `http://dashboard:5000`) instead of the host network.
- **One shared orchestration file.** Everything runs from the root `compose.yaml`. `compose.dev.yaml` is a development overlay and `infra/compose.isolated.yaml` an isolated throw-away overlay. `depends_on` only orders container start (`service_started`); each service reconnects by itself, except the example consumer. See [Startup dependencies](startup-dependencies.md) and [Docker Compose architecture](../operations/docker-compose-architecture.md).

## Primary journeys

See the [Flow registry](../flows/README.md):
- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update](../flows/camera-pose-update.md)

How to bring the system up in its different combinations: [Startup scenarios](../operations/startup-scenarios.md) · [Docker commands](../operations/docker-commands.md).

## Evidence and gaps

- **Evidence:**
  - Startup code: `services/camera-hub/app.py`, `services/dashboard/app.py`, `services/detector/detector/__main__.py`, `services/skysim/skysim/__main__.py`, `services/camera-node/pi_camera_node.py`.
  - Compose files: `compose.yaml`, `compose.dev.yaml`, `infra/compose.isolated.yaml`; resolved with `docker compose config`.
  - Dockerfiles: `services/*/Dockerfile`, described in [Dockerfiles](../operations/dockerfiles.md).
  - End-to-end check: `tests/smoke/compose-smoke.sh`, which passed 27/27 in isolation on 2026-11-01.
- **Not verified:** the real stack on host ports with the real `hub-state` volume; a real Raspberry Pi; GPU builds.
- **Open questions:** see [Documentation audit findings](../tasks/documentation-audit-findings.md). The main ones:
  - Whether the duplicate hub modules (`services/camera-hub/{base,file_source,remote_source}.py` next to `sources/`) are dead code. The registry imports only `sources/` (`registry.py:16-18`).
  - Whether the dashboard should handle `detector_info`.
  - *Answered by the reorganization:* the canonical multi-service network topology is now `compose.yaml`.
