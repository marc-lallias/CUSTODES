---
type: operations
status: current
confidence: verified
---
# Local development (without Docker)

These start commands come from the scripts, READMEs and Dockerfile `CMD`s named below. **None of them were run while writing this note.** Each service has its own `requirements*.txt`, and there is no shared environment. Do not read or commit `.env` files.

| Service | Working dir | Install | Start | Evidence |
|---|---|---|---|---|
| [Camera hub](../services/camera-hub.md) | `camera_service/service/hub/` | `pip install -r requirements.txt` | `./run.sh`: sets `CAMERAS_DIR=../cameras`, `VIDEO_DIR=../cameras/source_mp4`, `STATE_DIR=./state`, ports 8080/8765, then `python app.py` | `hub/run.sh`, `hub/Dockerfile` |
| [Camera node](../services/camera-node.md) | `camera_service/service/pi/` | `pip install -r requirements.txt` (`python3-picamera2` from apt on a Pi) | `python3 pi_camera_node.py --camera-id <id> --port 8000 --capture file --file <mp4> --config-file <pose.json>` | `pi_camera_node.py` argparse, camera README "Raspberry Pi node" |
| [Example consumer](../services/hub-consumer-example.md) | `camera_service/service/` | `websockets` | `python consumer/consumer.py --url ws://localhost:8765 --all --save-dir ./captured` | camera README "Quick start" |
| [Dashboard](../services/dashboard.md) | `dashboard_service/service/` | `pip install -r requirements.txt` | `HUB_WS_URL=ws://localhost:8765 python app.py`, then `http://localhost:5000` | dashboard README, `app.py:__main__` |
| [Detector](../services/detector.md) | `detector/detection-service/` | `pip install -r requirements.txt` (`requirements-dev.txt` for tools/tests) | `python -m detector --config config.yaml` (`--check` = validate only; `DETECTOR_CONFIG` sets the default path) | detector README, `detector/detection-service/detector/__main__.py:75-76` |
| Detector demo | same | `requirements-dev.txt` | `python -m tools.demo --seconds 20` (simulated hub + stand-in dashboard + detector) | detector README |
| Detector debug viewer | `detector/` | `requirements-viewer.txt` | `./run_debug.sh` → `viewer/debug_viewer.py --file ./detection-service/debug/latest.npz` | `detector/run_debug.sh` |
| [skysim](../services/skysim.md) | `simulator/skysim/` | `pip install -r requirements.txt` (Linux, Python 3.10+) | `python -m skysim --config config/sim_config.yaml` | skysim README |
| YOLO viewer (dev) | `camera_service/service/yolo-viewer/` | `requirements.txt` | `python3 yolo_ws_viewer.py --node ws://<node>:8000 [--no-yolo]` (`NODE_URL` env) | `yolo_ws_viewer.py:305`, `run-yolo.sh` |
| Notebooks (not a service) | repo root | — | `start-jupyter-notebook.sh` (`jupyter notebook --port=8888 --ip=0.0.0.0`) | script |

## Ports when everything runs locally

- Hub: 8080 and 8765.
- Node: 8000.
- Dashboard: 5000. The detector's stand-in dashboard also uses 5000.
- skysim: 6000–6003 and 8090.

Running the dashboard and `tools.demo` / `tools/mock_dashboard.py` at the same time therefore conflicts on port 5000.

The camera mocks in Compose play `cameras/source_mp4/camera_2.mp4` and `camera_3.mp4`. The hub's own sample cameras load from `cameras/` (`cameras.json`).

## Known discrepancies

- The camera README lists a node flag `--position`. `pi_camera_node.py` has no such flag, and the hub ignores poses without GPS.
- `hub/run.sh` hard-codes an `OSM_USER_AGENT` with a contact address. Keep it in mind if you copy the script.

See [Docker and runtime](docker-runtime.md) and [Testing](testing.md).
