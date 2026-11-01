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
| 3 | Detector emits `detector_info` (enabled) and can emit `detection_update`; the dashboard has no handler | `detector/outputs/dashboard.py:46-51`, `config.yaml`; search of `dashboard_service/service` | [detector-dashboard-socketio](../contracts/detector-dashboard-socketio.md) |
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
| 14 | Hub `WS_PUBLIC_URL` empty in compose; remote-browser access to 8765 unspecified | camera compose | [camera-hub](../services/camera-hub.md) |

Acceptance for closing an item: decision recorded (ADR in [decisions](../decisions/README.md) if architectural), code/config changed under explicit approval, and affected notes updated.
