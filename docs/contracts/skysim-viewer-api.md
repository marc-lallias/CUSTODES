---
type: contract
status: current
confidence: verified
contract_id: skysim-viewer-api
---
# Contract: skysim viewer API

## Participants and intent

- Producer: [skysim](../services/skysim.md), `simulator/skysim/skysim/viewer.py` (`make_app`, aiohttp).
- Consumers: browser (`skysim/web/index.html`), Docker health check, developers.
- Purpose: look at the simulated world and its ground truth from outside.

## Transport

- HTTP + WebSocket on `network.viewer_port` (8090 in `config/sim_config.yaml`), bind `network.bind_host`.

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

- `simulator/skysim/skysim/viewer.py`; `simulator/skysim/Dockerfile` HEALTHCHECK.
- Response schemas not catalogued — Unknown.
