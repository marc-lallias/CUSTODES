---
type: architecture
status: current
confidence: verified
snapshot: pre-reorganization (commit 465a88c, 2026-11-01)
---
# Service dependency map (before the reorganization)

> **Historical snapshot**: old paths and the old per-folder Compose projects. The connections
> themselves (protocols, ports, channels) did **not** change in the reorganization. Only file
> locations and the Compose wiring did. For the current wiring see
> [Startup dependencies](startup-dependencies.md) and
> [Docker Compose architecture](../operations/docker-compose-architecture.md).

## Diagram

```mermaid
flowchart LR
  subgraph camera_hub_project["compose project camera-hub (camera_service/service)"]
    H[hub<br/>:8080 HTTP · :8765 WS]
    P1[pi-mock-1<br/>:8000 → host 8001]
    P2[pi-mock-2<br/>:8000 → host 8002]
    C[consumer<br/>profile demo]
  end
  subgraph skysim_project["compose project skysim"]
    S[skysim<br/>:6000-6003 WS · :8090 HTTP]
  end
  subgraph det_project["compose project detection-service"]
    X[detector<br/>network_mode: host]
    MH[mock hub<br/>profile demo]
    MD[mock dashboard<br/>profile demo]
  end
  subgraph dash_project["dashboard_service/service/build"]
    D[web / custo-web<br/>:5000]
  end
  F[(mp4 files<br/>cameras/source_mp4)]
  B[Browser]
  P1 -- "WS node protocol<br/>ws://pi-mock-1:8000" --> H
  P2 -- "WS node protocol<br/>ws://pi-mock-2:8000" --> H
  S -- "WS node protocol<br/>ws://127.0.0.1:600x (host)" --> H
  F -- FileFrameSource --> H
  H -- "WS list + registry_event<br/>HUB_WS_URL" --> D
  D -- "HTTP MJPEG proxy<br/>HUB_HTTP_URL" --> H
  H -- "WS subscribe + frames<br/>ws://127.0.0.1:8765" --> X
  H -- "WS frames ws://hub:8765" --> C
  X -- "Socket.IO voxel_update<br/>DASHBOARD_URL" --> D
  B -- "HTTP + Socket.IO :5000" --> D
  B -- "HTTP :8080 + WS :8765" --> H
  B -- "HTTP :8090" --> S
```

## Connections

| # | Producer → consumer | Protocol | Host name used | Port | Endpoint / channel | Auth | Configured by | Evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | camera node → hub (hub is the **client**) | WebSocket, JSON control + binary frames | camera `url` stored in the hub (e.g. `ws://pi-mock-1:8000`) | 8000 | `hello`, `time_sync`, `get_config`, `set`, `ping`; binary frames | none | hub scene/camera records (`scenes.json`) | `camera_service/service/hub/sources/remote_source.py`, `pi/pi_camera_node.py` |
| 2 | skysim → hub (hub is the client) | same as 1 | `ws://127.0.0.1:600x` in `scenes/scene-1.json` | 6000–6003 | same as 1 | none | scene file camera `url`s | `simulator/skysim/skysim/node_server.py`, `skysim/scene.py:141-146` |
| 3 | mp4 files → hub | file read | — | — | `VIDEO_DIR` | — | `CAMERAS_DIR`, `VIDEO_DIR` | `hub/sources/file_source.py`, `hub/app.py:Settings` |
| 4 | hub → dashboard | WebSocket `list` / `cameras` / `registry_event` | `HUB_WS_URL` (compose: `ws://host.docker.internal:8765`; code default `ws://localhost:8765`) | 8765 | [Hub WebSocket API](../contracts/hub-websocket-api.md) | none | dashboard `config.py`, `build/docker-compose.yml` | `dashboard_service/service/hub_client.py` |
| 5 | dashboard → hub | HTTP proxy (MJPEG, JPEG) | `HUB_HTTP_URL` (compose: `http://host.docker.internal:8080`) | 8080 | `/api/cameras/<uid>/stream.mjpg`, `/snapshot.jpg` | none | dashboard `config.py` | `dashboard_service/service/app.py:_proxy_hub` |
| 6 | hub → detector | WebSocket `list`, `subscribe`, `ping` + binary frames | `HUB_URL` (compose default `ws://127.0.0.1:8765`, host network) | 8765 | [Hub WebSocket API](../contracts/hub-websocket-api.md), [frame envelope](../contracts/camera-frame-envelope.md) | none | `config.yaml` `hub.url`, env `HUB_URL` | `detector/detection-service/detector/hub_client.py` |
| 7 | detector → dashboard | Socket.IO client | `DASHBOARD_URL` (compose default `http://dashboard:5000` — not resolvable from the host network) | 5000 | `voxel_update`, `clear_voxels`, `detector_info` | none | `config.yaml` `outputs[].url`, env `DASHBOARD_URL` | `detector/detection-service/detector/outputs/dashboard.py` |
| 8 | hub → example consumer | WebSocket | `ws://hub:8765` (same compose project) | 8765 | `subscribe` + frames | none | env `HUB_URL` | `camera_service/service/consumer/consumer.py` |
| 9 | detector demo: mock hub / mock dashboard → detector | WebSocket / Socket.IO | `hub`, `dashboard` on network `cameras` | 8765 / 5000 | same as 6 / 7 | none | demo profile | `detector/detection-service/docker-compose.yml` |
| 10 | browser → hub, dashboard, skysim | HTTP, WebSocket, Socket.IO | host ports | 8080, 8765, 5000, 8090 | [Hub REST](../contracts/hub-rest-api.md), [Dashboard HTTP](../contracts/dashboard-http-api.md), [skysim viewer](../contracts/skysim-viewer-api.md) | none | — | route tables in each service |
| 11 | hub → OpenStreetMap tile server | HTTPS | provider from `MAP_TILE_PROVIDER` / `OSM_TILE_URL` | 443 | tiles | User-Agent policy | `OSM_USER_AGENT` | `camera_service/service/hub/mapview.py` |

## How the pieces were actually wired

- Each service family had **its own Compose project and network** (`camera-hub_default`, `skysim_default`,
  `detection-service_cameras`, the dashboard's `build_default`). Services in different projects could reach each other
  only through **host ports**, which is why the dashboard compose used `host.docker.internal` and the detector
  used `network_mode: host` with `127.0.0.1`.
- The **running** combination found on 2026-11-01 was `skysim` (container) + `detector` (container, host network).
  The hub and dashboard were not running. The detector's `HUB_URL=ws://127.0.0.1:8765` and skysim's scene URLs
  `ws://127.0.0.1:600x` both imply a hub started **natively on the host** (`hub/run.sh`, state in `hub/state/`).
- In the detector project, the `demo` stand-ins sat on network `cameras`. The detector itself used `network_mode: host`, so it
  could not reach them by name (`DASHBOARD_URL=http://dashboard:5000` does not resolve on the host network, and
  the mock hub published no port). The demo profile **did not work as written**. The intended wiring was
  the commented-out `networks: [cameras]`.

## Hard-coded addresses worth knowing

| Where | Value | Effect |
|---|---|---|
| `simulator/skysim/scenes/scene-1.json` | `ws://127.0.0.1:6000`–`6003` | only a hub on the host can use them |
| `detector/detection-service/docker-compose.yml` | `HUB_URL` default `ws://127.0.0.1:8765` | works only with `network_mode: host` |
| `camera_service/service/build_for_pi.sh` | `ssh marc@100.96.246.53` | deploys the node image to one specific Pi |
| `camera_service/service/yolo-viewer/run-yolo.sh` | `ws://172.20.10.10:8000` (+ commented `100.96.246.53`) | developer-local node address |
| `camera_service/test/*` | `/home/claude/camera-service/...` | tests not runnable from this checkout |

Related: [Repository inventory](repository-inventory.md) · [Interface inventory](interface-inventory.md) · [Component map](component-map.md).
