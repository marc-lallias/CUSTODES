---
type: task
status: proposed
confidence: inferred
priority: unknown
updated: 2026-11-01
---
# Documentation audit findings (open questions)

These are inconsistencies and questions found while populating the vault. Their status was re-checked after the **2026-11-01 reorganization** (see the [Reorganization report](../architecture/reorganization-report.md) and [ADR 0001](../decisions/0001-single-root-compose-project.md)).

Status values:

- **Fixed (reorg)**: fixed by the reorganization and verified on 2026-11-01.
- **Open**: still true in the current files. It needs a human decision before application code or infrastructure changes.
- **Partly fixed**: fixed for Docker, but still true somewhere else.
- **Closed**: clarified, no change needed.

Paths are the current ones. Old paths are given where they help.

## Findings from the initial audit

| # | Finding | Status | Evidence (current) | Affected |
|---|---|---|---|---|
| 1 | Example consumer Dockerfile copies a `requirements.txt` that did not exist | **Fixed (reorg)**: `services/hub-consumer/requirements.txt` (`websockets==17.0.1`) added; image `hub-consumer` builds (133 MB) | `services/hub-consumer/` | [hub-consumer-example](../services/hub-consumer-example.md) |
| 2 | Dashboard Dockerfile/compose in `build/` with `build: .`; the context lacked the app source and `requirements.txt` | **Fixed (reorg)**: Dockerfile moved to `services/dashboard/`, built from `compose.yaml` (`build: ./services/dashboard`), image built (264 MB) | `services/dashboard/Dockerfile`, `compose.yaml` | [dashboard](../services/dashboard.md) |
| 3 | Detector emits `detector_info` (enabled) and can emit `detection_update`; the dashboard has no handler | **Open** | `services/detector/detector/outputs/dashboard.py`, `services/detector/config.yaml`; search of `services/dashboard/` | [detector-dashboard-socketio](../contracts/detector-dashboard-socketio.md) |
| 4 | Stale duplicate hub modules `base.py`, `file_source.py`, `remote_source.py` next to `sources/*` (which the registry uses) | **Open** (moved unchanged) | `services/camera-hub/{base,file_source,remote_source}.py`, `services/camera-hub/registry.py` | [camera-hub](../services/camera-hub.md) |
| 5a | Camera tests hard-coded `/home/claude/camera-service/...` | **Fixed (reorg)**: paths now resolve from the repository root; the tests run (see [testing](../operations/testing.md)) | `services/camera-hub/tests/*`, `tests/integration/*` | [testing](../operations/testing.md) |
| 5b | `integration_test.sh` uses `POST /api/cameras`, which is not a route | **Open** (HTTP 405 observed 2026-11-01) | `tests/integration/integration_test.sh` | [hub-rest-api](../contracts/hub-rest-api.md) |
| 6 | Camera README shows node pose `{"position": [...]}` and a node flag `--position`; the hub ignores poses without GPS and the node has no `--position` | **Open** | `services/camera-hub/README.md`, `services/camera-hub/registry.py`, `services/camera-node/pi_camera_node.py` | [camera-pose-update](../flows/camera-pose-update.md) |
| 7 | Detector compose used `network_mode: host` with the `DASHBOARD_URL` default `http://dashboard:5000` (a service name) | **Fixed (reorg)** in `compose.yaml`: detector on the project network, `ws://hub:8765` / `http://dashboard:5000`; host peers via `host.docker.internal`. The **old container `detection-service-detector-1` still runs with the old host-network setup** until it is recreated (see #27) | `compose.yaml` service `detector` | [docker-runtime](../operations/docker-runtime.md) |
| 8 | skysim scene URLs `ws://127.0.0.1:600x` vs a hub in a bridge network | **Partly fixed**: skysim is now in the same project (profile `sim`) and reachable as `ws://skysim:600x`, as the smoke test verified. `services/skysim/scenes/scene-1.json` still contains `ws://127.0.0.1:600x`, which only a hub on the host can use (skysim takes only the port from each URL). 2026-11-25: in Compose, skysim and the hub share `infra/cameras/skysim-scene.json` with `ws://skysim:600x` | `services/skysim/scenes/scene-1.json`, `compose.yaml` | [skysim](../services/skysim.md) |
| 9 | `INTEGRATION.md` is referenced by the detector but not present | **Open** | `services/detector/README.md`, `detector/camera.py`, `tools/synth.py` | [detector](../services/detector.md) |
| 10 | Dashboard README described a `web_dashboard/` layout and Docker files inside the service | **Fixed (reorg)**: README now describes `services/dashboard/` and the root `compose.yaml` | `services/dashboard/README.md` | [dashboard](../services/dashboard.md) |
| 11 | Committed detector `config.yaml` has `debug.enabled: true` | **Open**: also the cause of the pre-existing `test_config.py` failure | `services/detector/config.yaml` (`debug:`) | [detector](../services/detector.md) |
| 12 | `detection_service/src` and `notebook/src` hold diverged copies of the geometry modules. Which is authoritative? | **Open** (now `research/detection_service/src`, `research/notebook/src`) | `diff -rq` | [code-copies](../architecture/code-copies.md) |
| 13 | Dashboard and detector demo stand-in both bound host port 5000 | **Partly fixed**: in Compose the stand-in `mock-dashboard` publishes `${MOCK_DASHBOARD_PORT:-5001}`. Native tools still default to 5000 (`tools.demo --dash-port`, `tools/mock_dashboard.py --port`, `tools/yolo-viewer` `--port`) | `compose.yaml`; tool argparse | [local-development](../operations/local-development.md) |
| 14 | ~~Hub `WS_PUBLIC_URL` unspecified~~ | **Closed**: the console falls back to `ws(s)://<page host>:<ws_port>`; set it only behind a proxy or another host name | `services/camera-hub/static/app.js` (`wsUrl`) | [camera-hub](../services/camera-hub.md) |
| 15 | After `sync_restart`, existing WS subscriptions to mp4 cameras appear to stay bound to stopped sources (no `camera_restarted` emitted). Inferred, not executed | **Open** | `services/camera-hub/registry.py` (`sync_restart`, `restart_camera`), `hub_ws.py` (`on_registry_event`), `sources/base.py` (`subscribe`) | [mp4-sync-restart](../flows/mp4-sync-restart.md) |
| 16 | Per-client `registry_event` queue (64) drops new events silently on overflow, so a slow client can miss changes | **Open** | `services/camera-hub/registry.py` | [hub-websocket-api](../contracts/hub-websocket-api.md) |
| 17 | Detector keeps byte copies of hub/dashboard code (`tools/mock_hub/hub_ws.py` SHA-pinned, `detector/protocol.py`, `tests/consumer.py`, `tests/send_voxels.py`), and `tools/mock_hub/protocol.py` already differs from the hub's | **Open**; a shared `packages/` is proposed in the [Backlog](backlog.md) | `services/detector/...`, `tests/test_integration.py` | [code-copies](../architecture/code-copies.md) |
| 18 | Two different example consumers: `services/camera-hub/consumer.py` vs `services/hub-consumer/consumer.py` (the Docker image uses the latter) | **Open** | `diff` | [hub-consumer-example](../services/hub-consumer-example.md) |

## New findings from the reorganization (2026-11-01)

| # | Finding | Status | Evidence | Affected |
|---|---|---|---|---|
| 19 | `render_scene_html.py` imports `vendor.map_manager` / `vendor.visualize`, but there is no `vendor/` package, so `/api/map/scene.html` probably fails (inferred; the endpoint was not called) | **Open** | `services/camera-hub/render_scene_html.py:42-43` | [camera-hub](../services/camera-hub.md) |
| 20 | `test_tiles.py` and `test_orientation.py` import `geo.CameraConfig`, which `geo.py` no longer defines (ImportError) | **Open** (pre-existing) | `services/camera-hub/tests/`, `services/camera-hub/geo.py` | [testing](../operations/testing.md) |
| 21 | `test_edge.py` and `test_dashboard.sh` expect cameras `camera_1`/`camera_3`; the committed descriptor defines `zenith`, `north_east` (6 of 19 edge checks fail; MJPEG/restart checks fail) | **Open** (pre-existing) | `services/camera-hub/tests/`, `infra/cameras/cameras.json` | [testing](../operations/testing.md) |
| 22 | The detector test suite rewrites the tracked file `services/detector/docs/consumer_output.txt` | **Open**: run it on a copy | `services/detector/tests/test_integration.py:68` | [testing](../operations/testing.md) |
| 23 | Detector test `test_the_service_only_talks_to_the_hub_and_the_dashboard` fails on this machine (IPv6 bind to `::1` seen by the network guard) | **Open** (pre-existing, environment-dependent) | `services/detector/tests/test_integration.py`, `tests/netguard.py` | [testing](../operations/testing.md) |
| 24 | The old detector compose `demo` profile could not work (stand-ins on network `cameras`, detector on the host network) | **Fixed (reorg)**: profile `detector-demo` (`mock-hub`, `mock-dashboard`, `detector-demo`) verified by the smoke test | `compose.yaml` | [docker-runtime](../operations/docker-runtime.md) |
| 25 | The old hub image baked the local `state/` into `/app` (696 files) | **Fixed (reorg)**: `services/camera-hub/.dockerignore` excludes `state/` and `tests/` | `.dockerignore`; image comparison | [docker-runtime](../operations/docker-runtime.md) |
| 26 | Runtime data left at old paths: native hub state `camera_service/service/hub/state/`, dashboard clips `dashboard_service/service/video_source/`, six venvs, research caches | **Open**: moves need owner approval; `run.sh` refuses to start until the hub state is moved | `services/camera-hub/run.sh` | [docker-runtime](../operations/docker-runtime.md) |
| 27 | Two old containers (`skysim`, project `skysim`; `detection-service-detector-1`, project `detection-service`) still run from the old layout. Two temporary untracked symlinks (`detector/detection-service`, `simulator/skysim`) keep their mount paths valid | **Open**: recreate them from `compose.yaml` after approval, then remove the symlinks | `docker ps`, `docker inspect` mounts (2026-11-01) | [docker-runtime](../operations/docker-runtime.md) |
| 28 | The `custodes` project reuses the volume `camera-hub_hub-state` created by project `camera-hub`; Compose prints a non-fatal "created for project camera-hub" warning | **Closed**: accepted trade-off ([ADR 0001](../decisions/0001-single-root-compose-project.md)) | `compose.yaml` `volumes:` | [docker-runtime](../operations/docker-runtime.md) |
| 29 | `detector` and `detector-demo` share the tag `detector:latest`, and only `detector` passes `TORCH`. Building `detector-demo` would replace a torch-enabled `detector:latest` with a NumPy-only image (inferred, not tested) | **Open** | `compose.yaml` services `detector`, `detector-demo` | [docker-runtime](../operations/docker-runtime.md) |
| 30 | Root builds retag `camera-node`, `custo-web`, `detector`, `skysim` `:latest`, which the old projects also use | **Open** until the old projects are retired; use `infra/compose.isolated.yaml` for trial builds | `compose.yaml` `image:` | [docker-runtime](../operations/docker-runtime.md) |
| 31 | `.gitignore` broad patterns `*state*`, `*cache*`, `*pics*`, `*video_source*` silently ignore any new file whose name contains those words (docs included) | **Open** | `.gitignore` | — |
| 32 | Nothing is committed yet. On 2026-11-01, while this note was written, `git status` showed the old paths as deleted and the new folders (`services/`, `infra/`, `tests/`, `tools/`, `research/`, `scripts/`, `archive/`, root Compose files) as untracked, so the moves are **not staged**. Rename detection happens when they are added and committed | **Open**: commit only with owner approval | `git status --short` | [reorganization-report](../architecture/reorganization-report.md) |
| 33 | `services/camera-hub/run.sh` and the default `OSM_USER_AGENT` in `compose.yaml` hard-code a personal contact address | **Open** (decision: keep or move to `.env`) | both files | [local-development](../operations/local-development.md) |

## Closing an item

To close an item:

- record the decision (an ADR in [decisions](../decisions/README.md) if it is architectural);
- change the code or config under explicit approval;
- update the affected notes.

Follow-up work is tracked in the [Backlog](backlog.md).
