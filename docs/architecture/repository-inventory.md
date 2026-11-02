---
type: architecture
status: current
confidence: verified
snapshot: pre-reorganization (commit 465a88c, 2026-11-01)
---
# Repository inventory (before the reorganization)

> **Historical snapshot.** This note records the repository **as it was before** the
> reorganization of 2026-11-01. Every path below is an **old** path. The current layout,
> and the old-to-new path mapping, are in [Target repository layout](target-repository-layout.md)
> and [Reorganization report](reorganization-report.md).

Evidence: `git ls-files` (305 tracked files), `git status --ignored`, `docker ps`, `docker volume ls`,
`docker image inspect`, `docker inspect` of the running containers, and the files cited per row.

## Tracked tree, by area

| Old path | Tracked files | What it is |
|---|---|---|
| `camera_service/service/hub/` | 28 | [Camera hub](../services/camera-hub.md): Flask console/REST :8080 + WebSocket API :8765 (`app.py`) |
| `camera_service/service/pi/` | 7 | [Camera node](../services/camera-node.md) (`pi_camera_node.py`, `pose_mock_*.json`, `camera.json`) |
| `camera_service/service/consumer/` | 3 | [Example hub consumer](../services/hub-consumer-example.md) (`consumer.py`, Dockerfile, .dockerignore) |
| `camera_service/service/cameras/` | 5 | Hub input: `cameras.json` descriptor template + `source_mp4/camera_{0..3}.mp4` (4 × 40 MB) |
| `camera_service/service/yolo-viewer/` | 4 | Dev tool: YOLO viewer for one node (`yolo_ws_viewer.py`, `yolo11n.pt`, `run-yolo.sh`) |
| `camera_service/service/` (files) | 3 | `docker-compose.yml` (project `camera-hub`), `build_pi.sh`, `build_for_pi.sh` |
| `camera_service/test/` | 6 | Hub/node tests and shell checks (hard-coded `/home/claude/camera-service/...` paths) |
| `camera_service/README.md` | 1 | Hub, node and consumer documentation |
| `dashboard_service/service/` | 31 | [Dashboard](../services/dashboard.md) (`app.py`, front end, `test/`), Docker files in `build/` |
| `detector/detection-service/` | 84 | [Detector](../services/detector.md): package, tests, tools (mock hub/dashboard), viewer, docs images, compose |
| `detector/` (files) | 2 | `run_debug.sh`, `detection-service.zip` (archive of the service as delivered: 92 files) |
| `simulator/skysim/` | 35 | [skysim](../services/skysim.md): package, tools, config, scene, compose |
| `simulator/` (files) | 2 | `scene-1.json` (identical to `skysim/scenes/scene-1.json`), `simulator.zip` (archive, 35 files) |
| `detection_service/` | 10 | Older geometry library (`src/`), its demo and `run.sh` — not a service |
| `notebook/` | 21 | Jupyter notebooks, a diverged copy of the geometry library in `src/`, `.ipynb_checkpoints/` |
| `demo/` | 9 | Demo scripts importing `src.*` (+ one `.ipynb_checkpoints` file) |
| `markedown/`, `read_me/` | 3 | Loose Markdown notes about the map/visualizer layer (the two `visualize.md` differ) |
| `start-jupyter-notebook.sh` | 1 | `jupyter notebook --no-browser --port=8888 --ip=0.0.0.0` |
| `docs/` | 61 | This vault (incl. tracked `.obsidian/` settings) |
| root | 5 | `AGENTS.md`, `CLAUDE.md`, `LICENSE`, `.gitignore`, `.vscode/CUSTODES_snippet.code-snippets` |

## Docker artefacts

| Kind | Path | Notes |
|---|---|---|
| Compose | `camera_service/service/docker-compose.yml` | `name: camera-hub`; services `hub`, `pi-mock-1`, `pi-mock-2`, `consumer` (profile `demo`); named volume `hub-state` |
| Compose | `dashboard_service/service/build/docker-compose.yml` | service `web`, container `custo-web`; `build: .` = the `build/` folder, which holds no app source → **unbuildable as written** |
| Compose | `detector/detection-service/docker-compose.yml` | `detector` (`network_mode: host`), demo stand-ins `hub`/`dashboard` on network `cameras` |
| Compose | `simulator/skysim/docker-compose.yml` | service/container `skysim` |
| Dockerfile | `camera_service/service/hub/Dockerfile` | `.dockerignore` does not exclude `state/` → local runtime state was baked into the image (696 files under `/app/state` in `camera-hub-hub:latest`) |
| Dockerfile | `camera_service/service/pi/Dockerfile` | copies only `requirements.txt` + `pi_camera_node.py` |
| Dockerfile | `camera_service/service/consumer/Dockerfile` | `COPY requirements.txt .` but the folder has **no** `requirements.txt` → build fails |
| Dockerfile | `dashboard_service/service/build/Dockerfile` | expects the service folder as context |
| Dockerfile | `detector/detection-service/Dockerfile` | targets `runtime` (default) and `demo` |
| Dockerfile | `simulator/skysim/Dockerfile` | ubuntu 24.04 + Mesa EGL |

## Untracked data next to the code (never moved by the reorganization)

| Old path | Size / entries | What it is |
|---|---|---|
| `camera_service/service/hub/state/` | 32 MB, 1007 entries (`scenes.json`, `map/`) | **Persistent** state of the hub when run natively with `run.sh` |
| `dashboard_service/service/video_source/` | 39 MB (`camera_1.mp4`) | Clips for the natively run dashboard (`VIDEO_FOLDER` default) |
| `dashboard_service/service/build/videos/` | empty | Bind-mount source of the old dashboard compose |
| `simulator/skysim/output/` | empty (root-owned, created by Docker) | skysim bind mount for truth logs |
| `detector/detection-service/debug/` | 1 file, tracked `latest.npz` (owner uid 10001) | detector debug snapshots (bind mount) |
| `detection_service/basemap_cache/`, `notebook/basemap_cache/` | caches | map tile caches (regenerable) |
| `detection_service/pics/`, `notebook/step*.png` | 1.7 MB + images | generated pictures |
| `doc_source/` | — | ignored folder (not inspected) |
| `.venv/` ×6 | — | `camera_service/.venv`, `detector/.venv`, `detection_service/.venv`, `dashboard_service/.venv`, `dashboard_service/service/.venv`, `camera_service/service/yolo-viewer/.venv` |

`.gitignore` uses broad patterns (`*state*`, `*cache*`, `*pics*`, `*video_source*`, `*.venv*`, `venv`).
Any **new** file whose name contains `state`, `cache` or `pics` is ignored silently.

## Docker runtime state found on the machine

| Object | Name | State | Relevance |
|---|---|---|---|
| Container | `skysim` (project `skysim`) | running, healthy | bind-mounts `simulator/skysim/{config,scenes,output}`; publishes 6000–6003, 8090 |
| Container | `detection-service-detector-1` (project `detection-service`) | running | `network_mode: host`; bind-mounts `detector/detection-service/config.yaml` (ro) and `debug/`; `HUB_URL=ws://127.0.0.1:8765` |
| Named volume | `camera-hub_hub-state` | exists | the hub's persistent state from the old camera compose project |
| Images | `camera-hub-hub`, `camera-hub-pi-mock-2`, `camera-node`, `custo-web`, `detector`, `skysim` (all `:latest`) | present | `custo-web` (2026-07-05) predates the dashboard's hub integration |

Nothing listened on 8080, 8765 or 5000: hub and dashboard were not running.

## Tests at the time

| Suite | Result before the reorganization |
|---|---|
| `detector/detection-service/tests` (`python -m pytest`) | **2 failed**, rest passed: `test_config.py::test_the_shipped_file_is_the_defaults` and `test_integration.py::test_the_service_only_talks_to_the_hub_and_the_dashboard` (an IPv6 `bind` to `::1` seen by the network guard). Run in a scratch copy; see [Reorganization report](reorganization-report.md) for counts |
| `camera_service/test/*` | not runnable as committed: hard-coded `/home/claude/camera-service/...` paths |
| `dashboard_service/service/test/*` | manual scripts against a running dashboard or hub |

Related: [Service dependency map](service-dependency-map.md) · [System overview](system-overview.md) · [Duplicated code](code-copies.md).
