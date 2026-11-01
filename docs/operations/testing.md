---
type: operations
status: current
confidence: verified
---
# Testing

No tests were run while writing this note. The inventory below comes from reading the files.

## Test inventory

| Test suite | Scope | Command | Dependencies | Evidence |
|---|---|---|---|---|
| Detector unit + integration | Motion, raycast vs reference DDA, camera model, tolerance, sync, outputs, debug sink, viewer, end-to-end against `tools/mock_hub` + `tools/mock_dashboard.py` | `python -m pytest` in `detector/detection-service/` | `requirements-dev.txt`; local sockets only (`tests/netguard.py`); optional torch | `pytest.ini` (`testpaths = tests`), `tests/test_*.py`, README "Tests" (claims 123 pass, `detector/detection-service/docs/test_results.txt`) |
| Hub edge cases | WS API errors and edge cases | `python test_edge.py` | **running hub** on `ws://127.0.0.1:8765`; hard-coded `sys.path` `/home/claude/camera-service/...` | `camera_service/test/test_edge.py` |
| Hub reconnect | `RemoteFrameSource` reconnect + clock re-sync | `python test_reconnect.py` | starts `pi_camera_node.py` subprocess; hard-coded paths | `camera_service/test/test_reconnect.py` |
| Hub tiles | OSM tile path against a local tile server; renderer thread-safety | `python test_tiles.py` | local HTTP server; VTK; hard-coded paths | `camera_service/test/test_tiles.py` |
| Hub map orientation | north-up rendering | `python test_orientation.py` | VTK | `camera_service/test/test_orientation.py` |
| Hub console smoke | page and static assets | `bash test_dashboard.sh` | starts hub; `rm -rf /tmp/state`; hard-coded paths | `camera_service/test/test_dashboard.sh` |
| Full camera stack | node + hub + REST + consumer | `bash integration_test.sh` | starts processes; hard-coded paths; uses `POST /api/cameras` (**not a current route**) | `camera_service/test/integration_test.sh` |
| Dashboard push | sphere push over Socket.IO | `python test/manual_push_test.py [--url]` | **running dashboard**; `python-socketio[client]` | `dashboard_service/service/test/manual_push_test.py` |
| Dashboard hub import | hub → dashboard translation | `python test/hub_import_test.py [--url ws://...]` | **running hub** | `dashboard_service/service/test/hub_import_test.py` |
| skysim probe | node protocol, headers, fps, latency | `python tools/hub_probe.py --scene scenes/scene-1.json --seconds 5` | running skysim (or a real node) | `simulator/skysim/tools/hub_probe.py`, README |
| skysim accuracy | GPS → metres conversion check | `python tools/check_accuracy.py` | — | `simulator/skysim/tools/check_accuracy.py` |

The camera-service scripts reference the hub's `vendor/map_manager` and `tests/test_scenes.sh`. Neither exists in this checkout. The scripts look ported from another environment, and none of the camera tests can run here without edits.

## Safety boundaries

- **Side effects:** `test_dashboard.sh` deletes `/tmp/state`. `integration_test.sh` and `test_dashboard.sh` start background processes on ports 8000, 8080 and 8765. Don't launch them automatically.
- **Live services:** `test_edge.py`, `hub_import_test.py`, `manual_push_test.py` and `hub_probe.py` need a running service.
- **Hardware:** none of the tests need a real camera; they use mp4 or `file` capture.
- **Network:** `test_tiles.py` uses a local tile server; the detector suite guards against outbound sockets.

## Reporting convention

For each test run, record the command, environment, result, failures, and whether it was actually executed. Don't mark tests as passing when they were not run.
