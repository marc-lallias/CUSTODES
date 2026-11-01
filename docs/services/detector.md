---
type: service
status: current
confidence: verified
service_id: detector
---
# Service: Detector (flying-object detection)

## Responsibility

Subscribes to camera frames from the [camera hub](camera-hub.md), detects per-camera motion, casts rays through a voxel grid of the scene, and reports voxels where several cameras agree. It sends results to the [dashboard](dashboard.md) and/or local files. It listens on no port.

The service directory is `detector/detection-service/`. The top-level `detection_service/` folder is a **different, older geometry library**, not this service.

## Implementation locations

- Source: `detector/detection-service/detector/`
  - `__main__.py` (`python -m detector`), `config.py`, `service.py`.
  - `hub_client.py` (hub session, reconnect, clock offset), `hub_source.py`, `protocol.py`.
  - `motion.py`, `raycast.py`, `voxel_grid.py`, `detect.py`, `coverage.py`, `tolerance.py`, `camera.py`, `backend.py` (numpy / torch), `snapshot.py`.
  - `outputs/` — sinks: `dashboard.py` (Socket.IO), `jsonl.py`, `debug_dump.py`, `payload.py`, `base.py` (registry `@register`).
- Config: `detector/detection-service/config.yaml`, read **once** at start. `${HUB_URL:-...}` / `${DASHBOARD_URL:-...}` placeholders are expanded from the environment.
- Entry point: `ENTRYPOINT ["python", "-m", "detector"]`, `CMD ["--config", "/app/config.yaml"]`; `--check` prints the resolved config without connecting.
- Dockerfile: `detector/detection-service/Dockerfile`, multi-stage: `runtime` (default), `demo` (adds `tools/`). Build arg `TORCH=none|cpu|cuda`. Runs as uid 10001.
- Compose: `detector/detection-service/docker-compose.yml`, service `detector` (image `detector:latest`); stand-ins `hub` and `dashboard` in profile `demo`.
- Dependencies: `requirements.txt` (`websockets>=12.0`, `python-socketio[asyncio_client]>=5.8`, numpy, …), `requirements-torch.txt`, `requirements-dev.txt`, `requirements-viewer.txt`.
- Tools: `tools/mock_hub/` (simulated hub, default `ws://127.0.0.1:8765`), `tools/mock_dashboard.py` (stand-in on port 5000), `tools/demo.py`, `tools/offline.py`, `tools/synth.py`, `tools/tolerance_sweep.py`, `tools/scene_report.py`, `tools/skysim_check.py`; `viewer/debug_viewer.py` reads debug snapshots (`detector/run_debug.sh`).

## Runtime

- Ports: none (Dockerfile comment; no `ports:` in compose). `network_mode: host` for `detector`; demo stand-ins on network `cameras`.
- Environment: `HUB_URL` (compose default `ws://127.0.0.1:8765`), `DASHBOARD_URL` (compose default `http://dashboard:5000`), `DETECTOR_CONFIG` (default path for `--config`, `detector/detection-service/detector/__main__.py:75`), `TORCH` build arg. `.env.example` documents `host.docker.internal` values.
- Volumes: `./config.yaml:/app/config.yaml:ro`; `./debug:/app/debug` (written when `debug.enabled: true`, which the committed config sets).
- Health check: none declared.

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md): `list`, `subscribe` (`cameras` from `hub.cameras`, `payload: "jpeg"`, `fps` = `hub.max_fps` if set), `ping`; scenes filtered client-side by `hub.scenes` (`service.py:_on_state`) | `detector/detection-service/detector/hub_client.py:90-143`, `detector/detection-service/detector/service.py:249-257` |
| In (frames) | Hub | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `detector/detection-service/detector/protocol.py` |
| Out (Socket.IO client) | [Dashboard](dashboard.md) | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `detector/detection-service/detector/outputs/dashboard.py` |
| Out (files) | Debug viewer | `.npz` snapshots in `debug/` | `detector/detection-service/detector/outputs/debug_dump.py` |

## Important workflows

- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)

## Testing and change impact

- `python -m pytest` in `detector/detection-service/` (`pytest.ini`: `testpaths = tests`). README reports 123 passing; recorded in `detector/detection-service/docs/test_results.txt` of that service. Not run during this documentation pass.
- `tests/netguard.py` and `conftest.py` exist; the README states a recorded run only opens sockets to hub and dashboard.
- Test copies of other services' code: `tests/consumer.py` (= `camera_service/service/hub/consumer.py`), `tests/send_voxels.py` (= `dashboard_service/service/send_voxels.py`), `tools/mock_hub/hub_ws.py` (= hub `hub_ws.py`, SHA-256 pinned), `detector/detection-service/detector/protocol.py` (= hub `protocol.py`). See [Duplicated code](../architecture/code-copies.md).
- Breaking changes affect the dashboard voxel handler and those copies.

## Unknowns / evidence

- The README and compose comments reference `INTEGRATION.md`; the file is not present in the repository.
- Compose default `HUB_URL=ws://127.0.0.1:8765` only works because of `network_mode: host`; the comments recommend `host.docker.internal`. Which deployment is canonical is Unknown.
- Committed `config.yaml` has `debug.enabled: true` — intended for production? Unknown.
