---
type: task
status: proposed
confidence: inferred
priority: unknown
---
# Documentation audit findings (open questions)

Inconsistencies and questions found while populating the vault. **None of them has been fixed.** Each one needs a human decision before application code or infrastructure changes.

| # | Finding | Evidence | Affected |
|---|---|---|---|
| 1 | Example consumer Dockerfile copies a `requirements.txt` that does not exist | `camera_service/service/consumer/Dockerfile`; folder listing | [hub-consumer-example](../services/hub-consumer-example.md) |
| 2 | Dashboard Dockerfile/compose in `build/` use `build: .`; the context lacks app source and `requirements.txt` (inferred, not built) | `dashboard_service/service/build/*` | [dashboard](../services/dashboard.md) |
| 3 | Detector emits `detector_info` (enabled) and can emit `detection_update`; the dashboard has no handler | `detector/detection-service/detector/outputs/dashboard.py:46-51`, `config.yaml`; search of `dashboard_service/service` | [detector-dashboard-socketio](../contracts/detector-dashboard-socketio.md) |
| 4 | Stale duplicate hub modules `hub/base.py`, `hub/file_source.py`, `hub/remote_source.py` (registry uses `sources/*`) | `hub/registry.py:16-18`; `diff` of the files | [camera-hub](../services/camera-hub.md) |
| 5 | Camera tests hard-code `/home/claude/camera-service/...`; `integration_test.sh` uses non-existent `POST /api/cameras` | `camera_service/test/*` | [testing](../operations/testing.md) |
| 6 | Camera README shows node pose `{"position": [...]}`; hub now ignores poses without GPS | `hub/registry.py` warning text | [camera-pose-update](../flows/camera-pose-update.md) |
| 7 | Detector compose: `network_mode: host` with `DASHBOARD_URL` default `http://dashboard:5000` (a service name) | `detector/detection-service/docker-compose.yml` | [docker-runtime](../operations/docker-runtime.md) |
| 8 | skysim scene URLs `ws://127.0.0.1:600x` vs a hub running in a bridge network | `simulator/skysim/scenes/scene-1.json`, camera compose | [skysim](../services/skysim.md) |
| 9 | `INTEGRATION.md` referenced by the detector but not present | detector README, compose comments | [detector](../services/detector.md) |
| 10 | Dashboard README describes a `web_dashboard/` layout and root-level Docker files | `dashboard_service/service/README.md` | [dashboard](../services/dashboard.md) |
| 11 | Committed detector `config.yaml` has `debug.enabled: true` | `config.yaml` `debug:` | [detector](../services/detector.md) |
| 12 | `detection_service/src` and `notebook/src` have diverged copies of the geometry modules; which is authoritative? | `diff -rq` | [system overview](../architecture/system-overview.md) |
| 13 | Dashboard and detector demo `dashboard` both bind host port 5000 | both compose files | [docker-runtime](../operations/docker-runtime.md) |
| 14 | ~~Hub `WS_PUBLIC_URL` unspecified~~ — clarified: console falls back to `ws(s)://<page host>:<ws_port>`; set it only behind a proxy/other host | `hub/static/app.js:wsUrl` | [camera-hub](../services/camera-hub.md) |
| 15 | After `sync_restart`, existing WS subscriptions to mp4 cameras appear to stay bound to stopped sources (no `camera_restarted` emitted) — inferred, not executed | `hub/registry.py:sync_restart`, `restart_camera`; `hub_ws.py:on_registry_event`; `sources/base.py:subscribe` | [mp4-sync-restart](../flows/mp4-sync-restart.md) |
| 16 | Per-client `registry_event` queue (64) drops new events silently on overflow; a slow client can miss changes | `hub/registry.py:48-63` | [hub-websocket-api](../contracts/hub-websocket-api.md) |
| 17 | Detector keeps byte copies of hub/dashboard code (`tools/mock_hub/hub_ws.py` SHA-pinned, `detector/detection-service/detector/protocol.py`, `tests/consumer.py`, `tests/send_voxels.py`); `tools/mock_hub/protocol.py` already differs from the hub's | `diff`, `tests/test_integration.py:24` | [code-copies](../architecture/code-copies.md) |
| 18 | Two different example consumers: `hub/consumer.py` vs `consumer/consumer.py` (the Docker image uses the latter) | `diff` | [hub-consumer-example](../services/hub-consumer-example.md) |

Acceptance for closing an item: decision recorded (ADR in [decisions](../decisions/README.md) if architectural), code/config changed under explicit approval, and affected notes updated.
