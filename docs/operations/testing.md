---
type: operations
status: current
confidence: verified
updated: 2026-11-01
---
# Testing

These are the test paths after the 2026-11-01 reorganization, with the **actual results** of the verification runs made that day. A result is reported only for a test that was executed. Everything else is marked **not run**.

## Test inventory and results

| Test suite | Path | Command (working dir) | Needs | Result 2026-11-01 |
|---|---|---|---|---|
| Detector unit + integration | `services/detector/tests/` (`pytest.ini`: `testpaths = tests`) | `python -m pytest` (`services/detector/`), **on a copy**, see Safety | `requirements-dev.txt`; local sockets only (`tests/netguard.py`); torch optional | **119 passed, 2 failed, 2 skipped**, identical to the baseline before the move. Both failures predate the move: `test_config.py::test_the_shipped_file_is_the_defaults` (committed `config.yaml` has `debug.enabled: true`) and `test_integration.py::test_the_service_only_talks_to_the_hub_and_the_dashboard` (an IPv6 bind to `::1` seen by the network guard on this machine) |
| Hub reconnect | `tests/integration/test_reconnect.py` | `python3 tests/integration/test_reconnect.py` (any dir; paths resolve from the repo root) | starts `services/camera-node/pi_camera_node.py` as a subprocess on port 8123 | **12/12 passed** (could not run before: `/home/claude` paths) |
| Full camera stack | `tests/integration/integration_test.sh` | `bash tests/integration/integration_test.sh` | starts node (8000) + hub (8080/8765) + consumer | **runs**: node, hub and consumer start from the new paths, and the consumer received about 180 frames from each of 4 cameras (median lag 2–3 ms). The "add the pi over REST" step uses `POST /api/cameras`, which is not a route (HTTP 405). That is a pre-existing problem |
| Hub WS edge cases | `services/camera-hub/tests/test_edge.py` | `python3 services/camera-hub/tests/test_edge.py` | **starts its own hub** (8080/8765, `STATE_DIR=/tmp/state`, `MAP_OFFLINE=1`) | **13/19**. The 6 failures need cameras `camera_1`/`camera_3`, which the committed descriptor (`zenith`, `north_east`) does not define. Pre-existing test/data mismatch |
| Hub console smoke | `services/camera-hub/tests/test_dashboard.sh` | `bash services/camera-hub/tests/test_dashboard.sh` | starts a hub; **deletes `/tmp/state`** | **runs**: page, static assets, `/api/health`, `/api/cameras`, `/api/consumers`, `/api/map/geojson`, `/api/stats` return 200; map render `3d`/`top`/`flat` returns 200 (pyvista, pyvista, pillow). The `camera_1` MJPEG and restart checks fail (same descriptor mismatch) |
| Hub scene import | `services/camera-hub/tests/test_import.py` | `python3 services/camera-hub/tests/test_import.py` (or in the image: `docker run --rm -v "$PWD":/repo:ro -w /repo --entrypoint python custodes-isolated/camera-hub:latest services/camera-hub/tests/test_import.py`) | none: temporary folders only; hub dependencies (`store`, `model`, `geo`) | **5/5 passed** on 2026-11-25 in `custodes-isolated/camera-hub`. Against the committed `store.py` before the change, 3 failed (export-shaped `cameras`, `scene_id` overwrite, shared skysim scene) |
| Dashboard hub scene | `services/dashboard/tests/test_hub_scene.py` | `python3 services/dashboard/tests/test_hub_scene.py` (or in the `custo-web` image) | none: offline, `HubImport` only | **4/4 passed** on 2026-11-25 |
| Hub tiles | `services/camera-hub/tests/test_tiles.py` | `python3 services/camera-hub/tests/test_tiles.py` | local tile server; VTK | **fails at import**: `from geo import CameraConfig` no longer exists in `geo.py`. Pre-existing, not fixed |
| Hub map orientation | `services/camera-hub/tests/test_orientation.py` | `python3 services/camera-hub/tests/test_orientation.py` | VTK | **fails at import** (same `geo.CameraConfig` error) |
| skysim scenarios and recorded mode | `services/skysim/tests/test_scenarios.py` | `docker run --rm -v "$PWD":/repo:ro -w /repo --entrypoint python skysim:latest services/skysim/tests/test_scenarios.py` (root), or `python -m pytest` on the file where the dependencies are installed | none: temporary folders only. The last test renders a small video (a few seconds; skipped without pyvista) | **12/12 passed** on 2026-12-21, in 5 s |
| Compose stack smoke | `tests/smoke/compose-smoke.sh` | `tests/smoke/compose-smoke.sh [--no-build] [--keep]` (any dir; it `cd`s to the root) | Docker; builds `custodes-isolated/*` images; isolated project `custodes-smoke` | **30/30 passed** on 2026-12-21 (27/27 on 2026-11-01, before the last three checks were added). Covers config; hub healthy; mounts; `/api/health`; sample scene imported; hub → `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000`, `ws://skysim:6000` (`hello` role `camera_node`); remote cameras added over REST receive frames (`ts_source` `sensor_corrected`) from pi-mock-1 and skysim; dashboard `GET /`, dashboard → hub WebSocket connected, `snapshot.jpg` proxy 200 `image/jpeg`; detector connected to `ws://hub:8765` with its dashboard output ready; consumer receives frames; skysim `/api/state` 200, then switched to a recorded scenario whose frames reach the hub; detector-demo connected to `ws://mock-hub:8765` |
| Dev overlay | `compose.dev.yaml` | isolated run | Docker | **passed**: dashboard source mount live, `GET /` 200 |
| Compose config | `compose.yaml` + overlays | `docker compose [--profile …] config -q` | Docker CLI (read-only) | **OK** for default, `demo`, `sim`, `detector-demo`, `'*'`, `+compose.dev.yaml`, `+infra/compose.isolated.yaml` |
| Native start checks | service folders | see [Local development](local-development.md) | — | dashboard (`HUB_ENABLED=0 python app.py`): `GET /` 200, `default_load/` auto-loaded; `python -m detector --check` reads `services/detector/config.yaml`; `run.sh` refuses with the legacy-state message |
| Dashboard push | `services/dashboard/test/manual_push_test.py` | `python test/manual_push_test.py [--url http://127.0.0.1:5000]` (`services/dashboard/`) | **running dashboard**; `python-socketio[client]` | **not run** |
| Dashboard hub import | `services/dashboard/test/hub_import_test.py` | `python test/hub_import_test.py [--url ws://…]` (`services/dashboard/`) | **running hub** | **not run** |
| skysim probe | `services/skysim/tools/hub_probe.py` | `python tools/hub_probe.py --scene scenes/scene-1.json --seconds 5` (`services/skysim/`) | running skysim (or a real node); writes `output/probe` | **not run** |
| skysim accuracy | `services/skysim/tools/check_accuracy.py` | `python tools/check_accuracy.py` (`services/skysim/`) | — | **run** in the image on 2026-12-21: at most 0.19 px between the rendered targets and the ideal camera model, the figures of `services/skysim/README.md` |
| Detector on the simulator's images | `services/detector/tools/skysim_check.py` | `python tools/skysim_check.py --skysim ../skysim` (`services/detector/`) | the dependencies of both services (the skysim image has them) | **run** in the skysim image on 2026-12-21 |

Also **not run**: the real stack on host ports with the real `camera-hub_hub-state` volume, a real Raspberry Pi (`services/camera-node/build_for_pi.sh`), `TORCH=cpu|cuda` builds, the YOLO viewer (`tools/yolo-viewer/`), and the notebooks and research code (`research/`).

The pre-existing failures are listed as open work in the [audit findings](../tasks/documentation-audit-findings.md) and the [Backlog](../tasks/backlog.md).

## Safety boundaries

- **Tracked file rewritten:** the detector suite rewrites the tracked file `services/detector/docs/consumer_output.txt` (`tests/test_integration.py:68`). Run it on a copy of the folder, for example `cp -r services/detector <scratch>/detector && cd <scratch>/detector && python -m pytest`, or restore the file afterwards.
- **`/tmp` side effects:** `services/camera-hub/tests/test_dashboard.sh` runs `rm -rf /tmp/state`. `test_edge.py`, `test_dashboard.sh` and `integration_test.sh` use `/tmp/state` as `STATE_DIR` and write `/tmp/hub.log`. The shell scripts also write `/tmp/pi.log`, `/tmp/dash.html` and similar files. Never point these at a real state directory.
- **Host ports:** `test_edge.py`, `test_dashboard.sh` and `integration_test.sh` start a hub on **8080/8765**. `integration_test.sh` also starts a node on **8000**, and `test_reconnect.py` one on **8123**. They collide with a running Compose `hub` or native hub. Stop those first, with approval, or run the tests elsewhere.
- **Background processes:** the shell scripts start background processes and kill them at the end. An interrupted run can leave a hub or node running.
- **Containers:** `tests/smoke/compose-smoke.sh` creates, starts and removes containers in its own project `custodes-smoke`. It uses no host ports and no fixed container names, tmpfs instead of `hub-state` and the output bind mounts, and read-only skysim config and scenes. So it is safe next to the live containers, but it still **starts containers and builds images**, which needs authorization. Its cleanup is `down --remove-orphans` (without `-v`) on its own project. `--keep` leaves that project running.
- **Live services:** `manual_push_test.py`, `hub_import_test.py` and `hub_probe.py` need a running service.
- **Hardware / network:** no test needs a real camera, since they use mp4 or `file` capture. `test_tiles.py` uses a local tile server, and the detector suite blocks outbound sockets.

## Reporting convention

For each run, record the command, environment, result and failures, and whether it was actually executed. Never mark a test as passing when it was not run.
