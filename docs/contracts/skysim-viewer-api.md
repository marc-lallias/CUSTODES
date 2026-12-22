---
type: contract
status: current
confidence: verified
contract_id: skysim-viewer-api
updated: 2026-12-21
---
# Contract: skysim viewer API

## Participants and intent

- Producer: [skysim](../services/skysim.md), `services/skysim/skysim/viewer.py` (`make_app`, aiohttp).
- Consumers: browser (`services/skysim/skysim/web/index.html`), Docker health check, developers.
- Purpose: look at the simulated world and its ground truth from outside, and choose the [scenario](../running/simulation-scenarios.md) to simulate.

## Transport

- HTTP + WebSocket on `network.viewer_port` (8090 in `services/skysim/config/sim_config.yaml`), bind `network.bind_host` (`0.0.0.0`).
- The root `compose.yaml` runs skysim only with `--profile sim` and publishes 8090 on the host (plus the camera ports 6000–6003).
- Authentication: none. Anyone who reaches the port can change the scenario or respawn the objects.

## Routes (`viewer.py`, module docstring and `make_app`)

| Method | Path | Purpose | In recorded mode |
|---|---|---|---|
| GET | `/` | viewer page | same page, without the 3-D view |
| GET | `/ws` | WebSocket, see below | the cameras' frames instead of the 3-D view |
| GET | `/api/scene` | static description: `mode`, `scenario`, cameras (reported + true pose), ROI, landmarks, objects | same |
| GET | `/api/state` | ground truth of this instant (objects ENU + GPS, visibility) and camera statistics. Health check target | same, plus `recording`. **503** (same body) until the video exists |
| POST | `/api/respawn` | new random objects | 409 |
| GET | `/api/scenarios` | the scenarios to choose from | same |
| POST | `/api/scenario` | run another scenario | same |
| GET | `/api/overview.jpg` | overview render; query `mode, camera, object, az, el, dist, fov, target` | 409 |
| GET | `/camera/<id>.jpg` | full-resolution frame as the hub gets it (JPEG, or PNG if the camera sends PNG) | same; 503 until the video exists |
| GET | `/camera/<id>.mjpg` | full-resolution MJPEG | same |
| GET | `/camera/<id>/preview.mjpg` | small MJPEG with truth rings | 409 |

## Scenarios

`GET /api/scenarios`:

```json
{"current": "swarm",
 "scenarios": [
   {"name": "default", "mode": "live", "description": "The settings of sim_config.yaml as they are", "error": null},
   {"name": "swarm", "mode": "recorded", "description": "Twelve drones close together over the centre", "error": null},
   {"name": "typo", "mode": null, "description": "", "error": "objects.shape must be sphere | drone | plane | box, got 'helicopter'"}]}
```

The files are read at each request, so a new or corrected file shows up without a restart.

`POST /api/scenario` with `{"name": "swarm"}`:

- `200 {"ok": true, "scenario": "swarm"}`: the simulator stops its cameras and restarts on that scenario. Every connection, this page's included, is closed and has to be opened again. Naming the current scenario restarts it, which generates its video again if it no longer matches the config.
- `400 {"error": "..."}`: no such scenario, or its file has a mistake. Nothing changes for the running one.

The choice is not stored: a restarted container goes back to `SKYSIM_SCENARIO`.

## `/ws`

Server → client:

- Text `{"type": "scene", ...}` on connection and on request: the body of `/api/scene`.
- Text `{"type": "state", ...}` four times a second: the body of `/api/state`.
- Binary frames, framed like those of a camera (4-byte big-endian header length, JSON header, JPEG or PNG):
  - live mode: the 3-D view. Header `{"type": "overview", "seq", "t", "epoch", "w", "h", "labels", "view"}`;
  - recorded mode: every frame of every camera. Header `{"type": "camera", "camera", "seq", "w", "h", "format", "labels"}`. `labels` are the visible objects with their pixel position (`x`, `y`), drawn by the page.

Client → server, text: `{"op": "scene"}`; in live mode also `{"op": "view", "view": {...}}` and `{"op": "respawn"}`.

## `recording`, in the state of a recorded scenario

| Field | Meaning |
|---|---|
| `playing` | `false` while the video is being generated |
| `progress` | generated so far, 0 to 1 |
| `seconds_left` | estimate for the generation, `null` when not known yet |
| `duration_s` | length of the video |
| `outdated` | what changed in the config since this video was made, as text (`"objects.count: 3 -> 5"`). Empty when it is up to date |

While a video plays, `t` is the position in it, in seconds.

## Verification

- `services/skysim/skysim/viewer.py`, `player.py` (`state_message`, `_send`), `scenarios.py` (`list_scenarios`); `services/skysim/Dockerfile:33-34` HEALTHCHECK (`GET http://127.0.0.1:8090/api/state`).
- Every route was requested in both modes on 2026-12-21, in throw-away containers: statuses as above, `POST /api/scenario` with an unknown name, a path and bodies that are not JSON or not an object (400 each time). The page was driven in Firefox through generation, refusals and switches in both directions.
- `tests/smoke/compose-smoke.sh`: `GET /api/state` 200, `POST /api/scenario`, and frames of the video reaching the hub (2026-12-21, isolated copy).
