---
type: operations
status: current
confidence: verified
updated: 2026-11-01
---
# Local development (without Docker)

This note covers running each service **natively** from its folder after the 2026-11-01 reorganization. For Docker, see [Docker and runtime](docker-runtime.md), [Startup scenarios](startup-scenarios.md) and [Docker development](docker-development.md). For mixed setups, where some services run natively and others in Docker, see [Startup scenarios](startup-scenarios.md).

Each service has its own `requirements*.txt` and there is no shared environment. Do not read or commit `.env` files.

## Virtual environments: create new ones

The six old venvs **stayed at the old paths**: `camera_service/.venv`, `detector/.venv`, `detection_service/.venv`, `dashboard_service/.venv`, `dashboard_service/service/.venv`, `camera_service/service/yolo-viewer/.venv`. A venv cannot be relocated: its scripts hard-code the absolute path where it was created. Create a fresh one in each new folder, for example:

```bash
cd services/dashboard
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

`.venv/` is git-ignored. Delete the old venvs only after the owner has reviewed them (see the [Backlog](../tasks/backlog.md)).

## Start commands

The working directory matters: every relative path below resolves against it.

| Service | Working dir | Install | Start | Evidence | Verified 2026-11-01 |
|---|---|---|---|---|---|
| [Camera hub](../services/camera-hub.md) | `services/camera-hub/` | `pip install -r requirements.txt` | `./run.sh`. It `cd`s to its own folder and sets `CAMERAS_DIR=../../infra/cameras`, `VIDEO_DIR=../../infra/cameras/source_mp4`, `STATE_DIR=./state`, `HTTP_PORT=8080`, `WS_PORT=8765`, `MAP_OFFLINE=0`, `OSM_USER_AGENT`, then runs `python app.py`. **Legacy-state guard:** see below | `services/camera-hub/run.sh` | the guard refuses with the legacy-state message (hub not started) |
| [Camera node](../services/camera-node.md) | `services/camera-node/` | `pip install -r requirements.txt` (on a Pi, `python3-picamera2` comes from apt) | `python3 pi_camera_node.py --camera-id pi_test --port 8000 --capture file --file ../../infra/cameras/source_mp4/camera_2.mp4 --config-file pose_mock_1.json` | `pi_camera_node.py` argparse (`--capture auto\|picamera2\|usb\|file`); `tests/integration/integration_test.sh` | through the integration tests |
| [Example consumer](../services/hub-consumer-example.md) | `services/hub-consumer/` | `pip install -r requirements.txt` (new: `websockets==17.0.1`) | `python3 consumer.py --url ws://localhost:8765 --all --save-dir ./captured` (`--url` defaults to `$HUB_URL` or `ws://localhost:8765`) | `consumer.py` argparse | through `integration_test.sh` |
| [Dashboard](../services/dashboard.md) | `services/dashboard/` | new venv, then `pip install -r requirements.txt` | `python app.py`, then open `http://localhost:5000`. Defaults: `HUB_WS_URL=ws://localhost:8765`, `HUB_HTTP_URL=http://localhost:8080`, `VIDEO_FOLDER=video_source` (relative to the working directory), `HUB_ENABLED=1`. Use `HUB_ENABLED=0 python app.py` to run without a hub | `services/dashboard/config.py`, `app.py` (`default_load/` auto-load) | `HUB_ENABLED=0`: `GET /` 200, `default_load/` auto-loaded |
| [Detector](../services/detector.md) | `services/detector/` | `pip install -r requirements.txt` (`requirements-dev.txt` for tools/tests, `requirements-torch.txt` optional) | `python -m detector --config config.yaml`. Add `--check` to validate the config and exit. `DETECTOR_CONFIG` sets the default path. `config.yaml` defaults: `${HUB_URL:-ws://localhost:8765}`, `${DASHBOARD_URL:-http://localhost:5000}` | `services/detector/detector/__main__.py:75-76`, `config.yaml:95,108` | `--check` reads `services/detector/config.yaml` |
| Detector demo | `services/detector/` | `requirements-dev.txt` | `python -m tools.demo --seconds 20` (simulated hub + stand-in dashboard + detector; `--hub-port` 8765, `--dash-port` 5000 by default) | `services/detector/tools/demo.py` | not run |
| Detector debug viewer | `services/detector/` | the script runs `pip install -r requirements-viewer.txt` **into the active environment** | `./run_debug.sh`. It `cd`s to its own folder and opens `./debug/latest.npz` with `viewer/debug_viewer.py` (needs `debug.enabled: true`) | `services/detector/run_debug.sh` | not run |
| [skysim](../services/skysim.md) | `services/skysim/` | `pip install -r requirements.txt` (Linux, Python 3.10+) | `python -m skysim --config config/sim_config.yaml` (viewer on `:8090`, cameras on `:6000-6003`) | `services/skysim/README.md` | not run |
| YOLO viewer (dev tool) | `tools/yolo-viewer/` | new venv + `pip install -r requirements.txt` | `python3 yolo_ws_viewer.py --node ws://<node>:8000 [--no-yolo]` (`NODE_URL`, `MODEL`, `DEVICE` env; its own web page on `--port`, default **5000**) | `tools/yolo-viewer/yolo_ws_viewer.py:305-313` | **not run** |
| Notebooks (not a service) | any (the script `cd`s to the repo root) | Jupyter in the active environment | `scripts/start-jupyter-notebook.sh` runs `jupyter notebook --no-browser --port=8888 --ip=0.0.0.0` and **serves the repository root**, as before when the script lived there. The notebooks are in `research/notebook/` | `scripts/start-jupyter-notebook.sh` | not run |

### Hub legacy-state guard (`services/camera-hub/run.sh`)

Before the move, the native hub kept its state (`scenes.json`, tile cache) in `camera_service/service/hub/state/`. That folder was deliberately **not** moved. `run.sh` now **exits with status 1** while `services/camera-hub/state` does not exist and `../../camera_service/service/hub/state` does. The error message shows the absolute path of the old folder and the command to run:

```bash
# owner approval required: moves the native hub's scenes and caches
mv camera_service/service/hub/state services/camera-hub/state      # from the repository root
```

Once `./state` exists, or the legacy folder is gone, `run.sh` runs `mkdir -p state` and starts normally. The Docker hub does **not** use this folder: it uses the named volume `camera-hub_hub-state` ([Docker and runtime](docker-runtime.md)).

### Dashboard clips

The native dashboard reads clips from `video_source/` under its working directory. The existing clips are still at `dashboard_service/service/video_source/`. Moving them needs owner approval: `mv dashboard_service/service/video_source services/dashboard/video_source`. In Docker the dashboard reads `/app/videos` instead, mounted from `services/dashboard/videos` (currently empty).

## Ports when everything runs locally

| Port | Native process | Conflicts |
|---|---|---|
| 8080, 8765 | hub (`run.sh`), also started by `test_edge.py`, `test_dashboard.sh`, `integration_test.sh` | the Compose `hub`; the detector demo's simulated hub (8765) |
| 8000 | camera node (`--port`) | `integration_test.sh` |
| 5000 | dashboard | `tools.demo` / `tools/mock_dashboard.py` (default `--port`/`--dash-port` 5000), the YOLO viewer (default `--port 5000`), the Compose `dashboard` |
| 6000–6003, 8090 | skysim | **the old `skysim` container currently holds these ports**, and so would the Compose `skysim` |
| 8888 | Jupyter | — |

A native skysim cannot start next to the running `skysim` container until that container is stopped, which needs owner approval.

## Talking to Docker services from native ones (and back)

- From the host, Compose services are reachable on their published ports, e.g. `ws://localhost:8765` for the hub.
- From a container to a native service, use `host.docker.internal` (the `dashboard` and `detector` declare `extra_hosts: host-gateway`), never `localhost`. For example, start only the detector with `HUB_URL=ws://host.docker.internal:8765` / `DASHBOARD_URL=http://host.docker.internal:5000` in `.env`, then `docker compose up -d --no-deps detector` (`.env.example`). This creates a container, so it needs authorization.

## Known discrepancies

- The camera README (`services/camera-hub/README.md`) still documents a node flag `--position` and `{"position": [...]}` poses. `pi_camera_node.py` has no `--position` flag. The hub logs a warning and ignores a pose that has `position` but no GPS (`services/camera-hub/registry.py`, around line 274).
- `services/camera-hub/run.sh` and the default `OSM_USER_AGENT` in `compose.yaml` hard-code a personal contact address. Set `OSM_USER_AGENT` when you copy them.
- `tools/yolo-viewer/run-yolo.sh` runs `source .venv/bin/activate` (no venv exists there yet) and hard-codes a node IP address.
- `services/camera-node/build_for_pi.sh` hard-codes the ssh target of the Pi. It was not run.

See [Testing](testing.md) and [Development workflow](development-workflow.md).
