---
type: contract
status: current
confidence: verified
contract_id: hub-rest-api
---
# Contract: Hub REST / HTTP API

## Participants and intent

- Producer: [Camera hub](../services/camera-hub.md), `services/camera-hub/web.py` (`create_app`), served by waitress (`HTTP_THREADS`, default 64).
- Consumers: hub console (`services/camera-hub/templates/dashboard.html`, `services/camera-hub/static/app.js`); [Dashboard](../services/dashboard.md) MJPEG/snapshot proxy (`services/dashboard/app.py:_proxy_hub`, base `HUB_HTTP_URL`; code default `http://localhost:8080`, `http://hub:8080` in `compose.yaml`); Docker health check (`services/camera-hub/Dockerfile:58-59`, `curl -fsS http://localhost:8080/api/health`); operators via curl.
- Purpose: manage scenes and cameras, inspect state, and view frames over HTTP.

## Transport

- HTTP on `HTTP_PORT` (default 8080), bind `HTTP_HOST`. Served by waitress in a thread (`threads=HTTP_THREADS`, `channel_timeout=600`); falls back to the Flask dev server if waitress is missing (`app.py:145-161`). JSON bodies. No authentication in code. The root `compose.yaml` (service `hub`) publishes it on host port 8080.

## Routes (verified in `web.py`)

| Method | Path | Notes |
|---|---|---|
| GET | `/` | console page |
| GET | `/api/tiles/<z>/<x>/<y>.png` | cached map tiles |
| GET | `/api/health` | used by the Docker HEALTHCHECK |
| GET | `/api/stats` | per-camera stream and clock stats |
| GET | `/api/state` | scenes + cameras + videos (console poll) |
| GET, POST | `/api/scenes` | list / create |
| GET, PATCH, PUT, DELETE | `/api/scenes/<scene_id>` | PATCH and PUT share one handler (`web.py:232-233`) |
| GET | `/api/scenes/<scene_id>/descriptor` | [Scene descriptor JSON](scene-descriptor-json.md) |
| GET | `/api/scenes/<scene_id>/export` | `Scene.to_dict()`: descriptor + `scene_id`, `name`, `colour`, `created_at`, `cameras` (object keyed by uid) — the `scenes.json` shape (`web.py:223-230`, `model.py:478-489`) |
| POST | `/api/scenes/import` | import `camera_x.json` descriptors |
| GET | `/api/cameras` | |
| POST | `/api/scenes/<scene_id>/cameras` | add a camera |
| GET, PATCH, PUT, DELETE | `/api/cameras/<camera_id>` | PATCH and PUT share one handler (`web.py:276-277`) |
| POST | `/api/cameras/<camera_id>/move` | move to another scene |
| POST | `/api/cameras/<camera_id>/restart` \| `/pause` \| `/resume` | |
| POST | `/api/cameras/pause-all`, `/api/cameras/resume-all` | |
| POST | `/api/cameras/sync-restart` | body `{"scene_id"?}` → `{"restarted","start_at","in_s"}` or `{"skipped":"no mp4 cameras"}` |
| GET | `/api/cameras/<camera_id>/frame.json` | latest header, no pixels |
| GET | `/api/cameras/<camera_id>/snapshot.jpg` | latest JPEG (`X-Frame-*` headers per `services/camera-hub/README.md`) |
| GET | `/api/cameras/<camera_id>/stream.mjpg` | MJPEG; `?fps=` per `services/camera-hub/README.md` |
| GET | `/api/map/render.png` | rendered map |
| GET | `/api/map/scene.html` | interactive 3-D export (subprocess) |
| GET | `/api/map/geojson` | |
| GET | `/api/consumers` | connected WebSocket clients |

Mutating routes emit a `registry_event` on the [Hub WebSocket API](hub-websocket-api.md) (`web.py` `registry.notify(...)` calls).

## Errors

- Error JSON shapes per route were not catalogued — Unknown / needs verification.
- MJPEG streams each hold one waitress thread (comment on `HTTP_THREADS` in `compose.yaml`, service `hub`).

## Verification

- Producer: `services/camera-hub/web.py:82-515`.
- Consumer: `services/dashboard/app.py:171-206` (`_proxy_hub`, `camera_stream`, `camera_snapshot`).
- Tests: `services/camera-hub/tests/test_dashboard.sh` (starts its own hub with `infra/cameras`; on 2026-11-01 the page, static assets, `/api/health`, `/api/cameras`, `/api/consumers`, `/api/map/geojson`, `/api/stats` and the map renders returned 200; its `camera_1` MJPEG/restart checks fail because `infra/cameras/cameras.json` defines no `camera_1`); `tests/integration/integration_test.sh` — it calls `POST /api/cameras`, **which is not a route** (HTTP 405, stale script); `tests/smoke/compose-smoke.sh` (`/api/health`, `/api/scenes`, `POST /api/scenes/<scene_id>/cameras`, `frame.json`, and `snapshot.jpg` through the dashboard proxy).

## Related flows

- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
