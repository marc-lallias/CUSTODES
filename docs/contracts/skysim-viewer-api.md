---
type: contract
status: current
confidence: verified
contract_id: skysim-viewer-api
---
# Contract: skysim viewer API

## Participants and intent

- Producer: [skysim](../services/skysim.md), `services/skysim/skysim/viewer.py` (`make_app`, aiohttp).
- Consumers: browser (`services/skysim/skysim/web/index.html`), Docker health check, developers.
- Purpose: look at the simulated world and its ground truth from outside.

## Transport

- HTTP + WebSocket on `network.viewer_port` (8090 in `services/skysim/config/sim_config.yaml`), bind `network.bind_host` (`0.0.0.0`).
- The root `compose.yaml` runs skysim only with `--profile sim` and publishes 8090 on the host (plus the camera ports 6000–6003).

## Routes (`viewer.py:150-160`)

| Method | Path | Purpose (from module docstring) |
|---|---|---|
| GET | `/` | viewer page |
| GET | `/ws` | WebSocket; client ops `view` (with `view` object), `respawn`, `scene` |
| GET | `/api/scene` | static description: cameras (reported + true pose), ROI, landmarks |
| GET | `/api/state` | live ground truth (objects ENU + GPS, visibility) — health check target |
| POST | `/api/respawn` | new random objects |
| GET | `/api/overview.jpg` | overview render; query `mode, camera, object, az, el, dist, fov, target` |
| GET | `/camera/<id>.jpg` | full-resolution frame as the hub gets it |
| GET | `/camera/<id>.mjpg` | full-resolution MJPEG |
| GET | `/camera/<id>/preview.mjpg` | small MJPEG with truth rings |

## Verification

- `services/skysim/skysim/viewer.py`; `services/skysim/Dockerfile:33-34` HEALTHCHECK (`GET http://127.0.0.1:8090/api/state`).
- `tests/smoke/compose-smoke.sh`: `GET /api/state` returned 200 inside the skysim container (2026-11-01, isolated copy).
- Response schemas not catalogued — Unknown.
