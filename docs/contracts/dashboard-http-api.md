---
type: contract
status: current
confidence: verified
contract_id: dashboard-http-api
---
# Contract: Dashboard HTTP API

## Participants and intent

- Producer: [Dashboard](../services/dashboard.md), `dashboard_service/service/app.py:create_app`.
- Consumers: browser (`templates/index.html`, `static/js/dashboard.js`), operators via curl.

## Transport

- HTTP on `DASHBOARD_PORT` (default 5000). No authentication.

## Routes (verified in `app.py`)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/` | `index.html` |
| POST | `/api/sphere/<action>` | `start` \| `stop` → `{"running"}`; other → 400 `{"error"}` |
| GET | `/api/videos` | which cameras have a clip in `VIDEO_FOLDER` |
| GET | `/api/cameras/<uid>/stream.mjpg` | proxied to hub `HUB_HTTP_URL` + same path |
| GET | `/api/cameras/<uid>/snapshot.jpg` | proxied to hub |
| GET | `/videos/<path:filename>` | `send_from_directory` with range requests; 404 if folder missing |
| GET | `/api/hub` | `{"enabled", ...hub.status(), ...hub_import.info(), "http_url", "scene"}` |
| GET | `/api/hub/scenes` | `hub_import.info()` |

Proxy behaviour (`app.py:_proxy_hub`, ~lines 171–198):
- Only uids the dashboard currently knows (`dashboard.cameras()`) are proxied; others → 404 `{"error":"unknown camera: <uid>"}`.
- Upstream open failure → 502 `{"error":"hub unreachable at <url>: ..."}`; timeout `HUB_STREAM_TIMEOUT_S` (default 20).
- The body is streamed in 64 KiB chunks with the upstream `Content-Type`; closing the browser card closes the hub connection.

## Verification

- `dashboard_service/service/app.py:133-330`.
- Tests: none automated.

## Related flows

- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
