---
type: contract
status: current
confidence: verified
contract_id: hub-rest-api
---
# Contract: Hub REST / HTTP API

## Participants and intent

- Producer: [Camera hub](../services/camera-hub.md), `camera_service/service/hub/web.py` (`create_app`), served by waitress (`HTTP_THREADS`, default 64).
- Consumers: hub console (`hub/templates/dashboard.html`, `hub/static/app.js`); [Dashboard](../services/dashboard.md) MJPEG/snapshot proxy (`dashboard_service/service/app.py:_proxy_hub`, base `HUB_HTTP_URL`); Docker health check; operators via curl.
- Purpose: manage scenes and cameras, inspect state, and view frames over HTTP.

## Transport

- HTTP on `HTTP_PORT` (default 8080), bind `HTTP_HOST`. Served by waitress in a thread (`threads=HTTP_THREADS`, `channel_timeout=600`); falls back to the Flask dev server if waitress is missing (`app.py:145-161`). JSON bodies. No authentication in code.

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
| GET | `/api/cameras/<camera_id>/snapshot.jpg` | latest JPEG (`X-Frame-*` headers per README) |
| GET | `/api/cameras/<camera_id>/stream.mjpg` | MJPEG; `?fps=` per README |
| GET | `/api/map/render.png` | rendered map |
| GET | `/api/map/scene.html` | interactive 3-D export (subprocess) |
| GET | `/api/map/geojson` | |
| GET | `/api/consumers` | connected WebSocket clients |

Mutating routes emit a `registry_event` on the [Hub WebSocket API](hub-websocket-api.md) (`web.py` `registry.notify(...)` calls).

## Errors

- Error JSON shapes per route were not catalogued — Unknown / needs verification.
- MJPEG streams each hold one waitress thread (compose comment on `HTTP_THREADS`).

## Verification

- Producer: `camera_service/service/hub/web.py:82-515`.
- Consumer: `dashboard_service/service/app.py:171-206` (`_proxy_hub`, `camera_stream`, `camera_snapshot`).
- Tests: `camera_service/test/test_dashboard.sh`, `integration_test.sh` — the latter calls `POST /api/cameras`, **which is not a route** (stale script).

## Related flows

- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
