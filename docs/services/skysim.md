---
type: service
status: current
confidence: verified
service_id: skysim
compose_service: skysim
compose_profile: sim
container_name: skysim
image: skysim:latest
source: services/skysim/
updated: 2026-12-21
---
# Service: skysim (simulated sky cameras)

> Source lives in `services/skysim/` since the 2026-11-01 reorganization (was `simulator/skysim/`, renamed as one directory). It runs from the root `compose.yaml` as service **`skysim`** in profile **`sim`**. Before, it was its own compose project `skysim`. Background: [Reorganization report](../architecture/reorganization-report.md), [ADR 0001](../decisions/0001-single-root-compose-project.md).

## Purpose

skysim stands in for real [camera nodes](camera-node.md). It reads a scene exported by the hub and renders what each camera would see in a 3-D world (ground, sky with an azimuth/elevation grid, landmarks, random flying objects). It serves each camera on its own WebSocket with the [camera node protocol](../contracts/camera-node-protocol.md). A web viewer shows the ground truth. It is a development and test tool, not production.

What it simulates is a **scenario**, a short YAML file, and each scenario runs in one of two modes (since 2026-12-21):

- `live`: every image is rendered when it is due, and the viewer shows the scene in 3-D.
- `recorded`: the images are played from a video of the scenario. The video is generated first if there is none that matches the config. The renderer is not loaded while it plays.

How to choose one, add one or prepare its video: [Simulation scenarios](../running/simulation-scenarios.md).

## Internal architecture

All paths are relative to `services/skysim/`.

| Part | Files / symbols | Role |
|---|---|---|
| Startup | `skysim/__main__.py` — `main()`, `run()`, `Choice`, `watch_config()` | CLI, aiohttp viewer site, follows the config files (every 1 s). When the viewer picks another scenario, stops everything and replaces the process (`os.execv`) |
| Scenarios | `skysim/scenarios.py` — `load_run()`, `list_scenarios()`, `add_arguments()` | Which files make up a scenario, its mode and its scene. Used by the simulator and by the recorder |
| Camera servers | `skysim/node_server.py` — `SimNode` | One WebSocket server per scene camera, `pi_camera_node.py` protocol, 2-frame queue per client |
| Live mode | `skysim/renderer.py` — `Engine`; `world.py`, `objects.py`, `camera_model.py`, `postproc.py`, `textures.py` | VTK/PyVista off-screen rendering through EGL, noise/blur/JPEG |
| Recorded mode | `skysim/player.py` — `Player` | Takes the place of `Engine`: sends each image of the video when it is due, read from disk, never decoded |
| Making a video | `skysim/recorder.py` — `python -m skysim.recorder` | A process of its own, started by `Player` when needed. Drives `Engine` at exact instants, as fast as the CPU allows |
| Video files | `skysim/recording.py` — `content_of()`, `why_generate()`, `Recording`, `AviWriter` | Motion JPEG AVI, truth, and whether an existing video still matches the scenario |
| Shared by both modes | `skysim/runtime.py` — `CameraRuntime`, `pack_frame()`, `TruthLog` | Client queues, frame header, truth log. Must stay free of VTK, OpenCV and SciPy |
| Scene | `skysim/scene.py` — `load_scene`, `_port_of` | Reads the hub export. **Only the port** of each camera `url` is used |
| Geodesy | `skysim/geodesy.py` | Exact WGS84 (geodetic → ECEF → ENU) |
| Config | `skysim/config.py` — `load_config`, `validate`, `LIVE_SECTIONS = ("image", "objects")` | Defaults, then `config/sim_config.yaml`, then the scenario. A wrong value is refused with the name of its key |
| Viewer | `skysim/viewer.py` — `make_app`; `skysim/web/index.html` | [skysim viewer API](../contracts/skysim-viewer-api.md) |
| Tools | `tools/hub_probe.py`, `tools/check_accuracy.py` | Connects like the hub / accuracy check |
| Tests | `tests/test_scenarios.py` | Scenario files, recorded mode ([Testing](../operations/testing.md)) |
| Data | `config/sim_config.yaml`, `config/scenarios/*.yaml`, `scenes/scene-1.json` | Common settings, scenarios and the sample scene. `archive/scene-1.json` is a byte-identical copy that nothing uses |

## Entry points

| Mode | Command | Working directory |
|---|---|---|
| Container | `CMD ["python", "-m", "skysim", "--config", "/app/config/sim_config.yaml"]` (no `ENTRYPOINT`, runs as root) | `/app` |
| Native | `python -m skysim --config config/sim_config.yaml` | `services/skysim/` (the `--config` default `config/sim_config.yaml` is relative to the current directory) |
| Making a video | `python -m skysim.recorder --scenario <name> [--force]` | `/app`, or `services/skysim/` |
| CLI options | `--scenario` (env `SKYSIM_SCENARIO`, default `default`), `--mode` (env `SKYSIM_MODE`, overrides the file), `--list`, `--config` (env `SKYSIM_CONFIG`), `--scene` (env `SKYSIM_SCENE`), `--log-level` (env `LOG_LEVEL`, default `INFO`) | `skysim/scenarios.py`, `add_arguments()` |

Which scene is used, first match first: `--scene`, the `scene:` of the scenario file, `SKYSIM_SCENE`, the `scene:` of `sim_config.yaml` (`load_run`). So a scenario that names a scene gets it even in Compose, where `SKYSIM_SCENE` is set.

A `scene:` path is resolved relative to the file it is written in when it does not exist as given (`config.locate`). `recording.dir` is relative to its file, unless it is absolute.

## Dependencies

- **Other services:** none at startup. skysim is a server: the [camera hub](camera-hub.md) (or `tools/hub_probe.py`, or the detector's `tools/skysim_check.py`) connects to it. It has no `depends_on`, and nothing depends on it.
- **Input:** a scene in the hub's export shape ([Scene descriptor JSON](../contracts/scene-descriptor-json.md), hub export variant).
- **Python** (`requirements.txt`): `pyvista==0.49.0`, `vtk==9.7.0`, `numpy>=1.26`, `scipy>=1.11`, `opencv-python-headless>=4.9`, `pillow>=10.0`, `pyyaml>=6.0`, `websockets>=14.0`, `aiohttp>=3.9`.
- **System libraries** (Dockerfile, `apt-get`): `libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libglx-mesa0 libgles2 libgbm1 libopengl0 libglib2.0-0 fonts-dejavu-core`.

## Contracts

| Direction | Other side | Contract | Evidence |
|---|---|---|---|
| In (WS server) | [Camera hub](camera-hub.md) | [Camera node protocol](../contracts/camera-node-protocol.md) | `skysim/node_server.py` docstring |
| In (HTTP/WS) | Browser | [skysim viewer API](../contracts/skysim-viewer-api.md) | `skysim/viewer.py`, `make_app()` |
| In (file) | Hub scene export | [Scene descriptor JSON](../contracts/scene-descriptor-json.md) (hub export variant) | `scenes/scene-1.json`, `skysim/scene.py` |

Flow: [Live frame streaming](../flows/live-frame-streaming.md) (skysim stands in for a node).

## Configuration and environment variables

**`services/skysim/config/sim_config.yaml`** (every key optional, commented in the file) holds the settings all scenarios start from. A file of `services/skysim/config/scenarios/` can change any of them.

| Section | Notable keys | Applied (live mode) |
|---|---|---|
| top level | `mode: live` (or `recorded`), `scene: ../scenes/scene-1.json`, `seed: 42`, `description` (shown in the list of scenarios) | restart |
| `recording` | `duration_s: 60`, `dir: ../output/recordings` | restart |
| `network` | `bind_host: 0.0.0.0`, `viewer_port: 8090`, `ws_compression: false` | restart |
| `cameras` | `fps: 5` (was 15 until 2026-12-20: the detector only uses ~4-5 frames/s per camera, see below), `jpeg_quality: 80`, `format: jpeg`, `hub_can_override: false`, `synchronized: true`, pose errors, `overrides` | restart |
| `objects` | `count: 3`, `shape: drone`, `size_m`, `speed_mps`, `trajectory`, `zone`, `custom` | **live** |
| `image` | `noise_sigma`, `blur_sigma_px`, `min_mesh_px`, … | **live** |
| `world`, `viewer` | ground, sky grid, landmarks / viewer fps and size | restart |
| `truth` | `log_file: null` (for example `/app/output/truth.jsonl`) | restart |

"Live" means saving the file applies the change (`LIVE_SECTIONS`, `watch_config`), in the scenario file as in `sim_config.yaml`. For the other sections, run `docker compose --profile sim restart skysim`.

In recorded mode nothing is applied while the video plays. If the change shows in the images, the log and the page say so, and the page offers to generate the new video.

Environment variables:

| Variable | Default | Set by | Notes |
|---|---|---|---|
| `LOG_LEVEL` | `INFO` | `compose.yaml` `INFO`; `compose.dev.yaml` `DEBUG` | Default of `--log-level` |
| `SKYSIM_SCENARIO` | `default` | `${SKYSIM_SCENARIO:-default}` in `compose.yaml` | Name of a file in `config/scenarios/`, without `.yaml`. `default` is `sim_config.yaml` alone, unless a `default.yaml` exists |
| `SKYSIM_MODE` | unset | `${SKYSIM_MODE:-}` in `compose.yaml` | `live` or `recorded`, for every scenario, whatever its file says |
| `SKYSIM_SCENE` | unset | `${SKYSIM_SCENE:-/data/cameras/skysim-scene.json}` in `compose.yaml` | The scene shared with the hub, for scenarios that do not name one |
| `LP_NUM_THREADS` | all cores | `${LP_NUM_THREADS:-4}` in `compose.yaml` (since 2026-12-20) | Read by Mesa llvmpipe, not by skysim's Python code. Also applies while a video is made |
| `VTK_DEFAULT_OPENGL_WINDOW` | `vtkEGLRenderWindow` | Dockerfile `ENV`; `__main__.py` `os.environ.setdefault` | Headless EGL rendering |
| `SKYSIM_CONFIG` | `config/sim_config.yaml` | not set in compose | Scenarios are looked for in `scenarios/` next to that file |

`SKYSIM_SCENARIO`, `SKYSIM_MODE`, `SKYSIM_SCENE` and `LP_NUM_THREADS` are listed in the root `.env.example`.

## Ports

| Port | Use | Evidence |
|---|---|---|
| 6000-6003/tcp | One camera WebSocket per scene camera. The port comes from each camera's `url` in the scene (`_port_of`, `skysim/scene.py`). `scene-1.json` uses 6000-6003 | `EXPOSE 6000-6003 8090`, compose `6000-6003:6000-6003` |
| 8090/tcp | Web viewer and HTTP API (`network.viewer_port`) | compose `8090:8090` |

A different scene with other ports needs matching changes to `ports:` in `compose.yaml` (inferred: compose publishes only 6000-6003).

## Network and DNS: the camera URL issue

- In the root project, skysim is on `custodes_default`. A hub **in the same project** reaches it as **`ws://skysim:6000` … `ws://skysim:6003`**. The smoke test verified this: `hello` with `role camera_node` from `ws://skysim:6000`, and a remote camera added to the hub over REST with `ws://skysim:6000` delivered frames (`ts_source sensor_corrected`).
- **The problem:** `scenes/scene-1.json` still lists the camera URLs as `ws://127.0.0.1:6000` … `6003`. skysim only takes the **port** from them, so it serves correctly either way. A hub *container* that uses these URLs, however, connects to its own loopback and never reaches skysim (the camera stays "reconnecting", see [Camera hub](camera-hub.md)). Only a hub running **natively on the host** can use `ws://127.0.0.1:600x`, through the published ports.
- **Applied (2026-11-25): one shared scene file.** `infra/cameras/skysim-scene.json` is `scene-1.json` with its camera URLs set to `ws://skysim:6000` … `6003` (plus a `_comment`). In `compose.yaml`, skysim mounts `./infra/cameras` read-only at `/data/cameras` and reads that file through `SKYSIM_SCENE` (default `/data/cameras/skysim-scene.json`). The hub imports the same file from its own `/data/cameras` at startup, so both run the same scene with no manual step. See [Scene descriptor JSON](../contracts/scene-descriptor-json.md) for the import rules (import once per file name, `scene_id` collision guard).
  - Verified on 2026-11-25 outside Compose: `SceneStore.import_descriptors` in the hub image imported `simu-11` with NE/NW/SE/SW at `ws://skysim:600x` and their gps/azimuth/elevation/fov; `load_scene` in the skysim image served the same four cameras on ports 6000-6003. The full stack was **not** started.
  - `services/skysim/scenes/scene-1.json` is unchanged and remains the image default and the scene for a native run (`ws://127.0.0.1:600x` for a hub on the host).
- **Other ways to register skysim cameras by hand (still valid):**
  1. Add the cameras to the hub as remote cameras with `ws://skysim:600x`: `POST /api/scenes/<scene_id>/cameras` with `"kind": "remote"` ([Hub REST API](../contracts/hub-rest-api.md)). Verified by `tests/smoke/compose-smoke.sh`.
  2. Change an existing hub camera's URL: `PATCH /api/cameras/<camera_id>` with `{"url": "ws://skysim:6000"}`. `store.update_camera` restarts the source when the URL changes. Read from code, not run.
  3. Use `ws://skysim:600x` in the scene file. This is what `infra/cameras/skysim-scene.json` does (see above); a hub on the host cannot use those URLs.
  4. Run the hub natively on the host and keep `ws://127.0.0.1:600x`.
- The old setup ran skysim in its own project/network. How the old hub container reached it is Unknown.

## Volumes and bind mounts

| Mount | Mode (`compose.yaml`) | Isolated overlay | Purpose |
|---|---|---|---|
| `./services/skysim/config` → `/app/config` | read-write | read-only | `sim_config.yaml` and `scenarios/`, hot reload |
| `./services/skysim/scenes` → `/app/scenes` | read-write | read-only | Scene files |
| `./infra/cameras` → `/data/cameras` | read-only | read-only | The scene shared with the hub (`skysim-scene.json`, selected by `SKYSIM_SCENE`) |
| `./services/skysim/output` → `/app/output` | read-write | tmpfs | Videos of the recorded scenarios (`recordings/`, about 77 MB a minute each), truth log, probe output (stateful, git-ignored: `.gitignore` `services/skysim/output/`; excluded from the image by `.dockerignore`) |

The container runs as root, so files it writes to `output/` are root-owned (the folder itself is owned by root).

## External hardware and software

- **No GPU and no display needed.** Rendering runs on the CPU through Mesa **llvmpipe** via **EGL** (Dockerfile comment, README "Performance"). Mesa uses all cores; `LP_NUM_THREADS` limits it (4 in `compose.yaml`).
- CPU cost is significant. The README reports 3.75-5 fps per camera (of 15) in a 1-CPU sandbox with a hub on all four cameras. Frames are dropped on the time grid, never stamped late.
- Measured 2026-12-20 on a 16-core host (simu-11, 4 cameras, hub + detector + dashboard running): all cores and `fps: 15` used ~5.9 cores and delivered 7-9 fps per camera; `LP_NUM_THREADS=6` ~4.5 cores for 5.5-7 fps; `LP_NUM_THREADS=4` with `fps: 5` ~3.3 cores for the full 5 fps, no drops. The detector consumed ~4-5 frames/s per camera in every case, so frames above that were skipped by the detector anyway. Source: `docker stats` and the detector's per-camera `used`/`dropped` counters.
- Measured 2026-12-21 on the same host with `LP_NUM_THREADS=4`, 4 cameras at 5 fps (`docker stats`):

  | | CPU | Memory |
  |---|---|---|
  | live, hub connected, no page | 1.8 cores | 1.0 GB |
  | live, viewer page open | 3.0 cores | 1.0 GB |
  | recorded, hub connected, no page | under 1 % of one core | 37 MB |
  | recorded, hub connected and page open | 1.7 % of one core | 45 MB |
  | while a 60 s video is made (28 s) | 4 cores, at low priority (`nice 10`) | 1.0 GB, 1.8 GB for a moment at the start, all given back at the end |

  Linux also keeps the part of the video it has read in its file cache, up to the size of the video. It takes that memory back when something else needs it. `docker stats` normally leaves it out, but may count some of it with a video of several minutes.
- Optional NVIDIA GPU: the README says that running the container with the NVIDIA runtime lets VTK's EGL window use the GPU. Not configured in `compose.yaml` and not verified.
- The image is large: 1.48 GB (`ubuntu:24.04` + VTK).

## Docker build

- `services/skysim/Dockerfile`: `ubuntu:24.04`, Mesa/EGL packages, venv in `/opt/venv`, `pip install -r requirements.txt`. It copies `skysim/`, `tools/`, `config/` and `scenes/`, creates `/app/output`, runs `EXPOSE 6000-6003 8090`, declares a `HEALTHCHECK` and `CMD`.
- Build: `docker compose --profile sim build skysim` (image `skysim:latest`). Throw-away copy: `docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated --profile sim build skysim` (image `custodes-isolated/skysim:latest`).
- More: [Dockerfiles](../operations/dockerfiles.md).

## Standalone startup

From the repository root. See also [Startup scenarios](../operations/startup-scenarios.md) and [Docker commands](../operations/docker-commands.md).

```bash
docker compose --profile sim up -d --build skysim   # skysim alone (no depends_on)
SKYSIM_SCENARIO=swarm docker compose --profile sim up -d skysim   # on another scenario
docker compose --profile sim up -d --build          # default stack + skysim
docker compose --profile sim restart skysim         # after editing non-live config sections
docker compose --profile sim logs -f skysim
docker compose --profile sim ps skysim              # shows (healthy) once /api/state answers
```

Viewer: `http://localhost:8090`. Dev overlay (`compose.dev.yaml`) only sets `LOG_LEVEL: DEBUG`.

Natively (Linux, Python 3.10+ per the service README), from `services/skysim/`. Not verified in this pass. The host needs EGL/Mesa libraries equivalent to the Dockerfile's `apt-get` list (inferred).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m skysim --config config/sim_config.yaml
```

## Tests and health verification

- **Health check** (image): `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/state', timeout=4)"`. It runs every 30 s, with a 5 s timeout and a 90 s start period. No retries are set, so Docker's default applies. While a video is being made, `/api/state` answers 503.
- **Scenario tests**, offline, in the image: `docker run --rm -v "$PWD":/repo:ro -w /repo --entrypoint python skysim:latest services/skysim/tests/test_scenarios.py`. 12/12 passed on 2026-12-21. They cover what a scenario file changes, the mistakes it is refused for, when a video is made again, the video files, the timeline of the player, what a hub receives, and that the recorded mode never loads VTK, OpenCV or SciPy. The last one records a small scenario for real.
- **Verified 2026-12-21**, live mode unchanged by the split into two modes: images, headers, `/api/state` and scene messages of the new code are identical to those of the code before it, for the same instants.
- **Verified 2026-12-21**, isolated copy of the whole stack: scenarios switched while the hub and the detector ran ([Simulation scenarios](../running/simulation-scenarios.md#verification)).
- **Verified 2026-11-01** (`tests/smoke/compose-smoke.sh`, isolated copy):
  - skysim healthy.
  - skysim sees `/app/config/sim_config.yaml` and `/app/scenes/scene-1.json`.
  - The hub container gets a `hello` from `ws://skysim:6000`.
  - A remote camera with `ws://skysim:6000` delivers frames into the hub.
  - `GET /api/state` returns 200.
- Image equivalence: the `/app` file list of the rebuilt image is identical to the user's existing `skysim:latest` image, and so are `Cmd`, `WorkingDir`, `ExposedPorts` and `Healthcheck`.
- Tools: `python tools/check_accuracy.py --save output/accuracy` (run in the image on 2026-12-21: same figures as in the service README) and `python tools/hub_probe.py --scene scenes/scene-1.json --seconds 5` (connects like the hub; `--truth`, `--out` write to `output/`; not run). The detector has `tools/skysim_check.py`, which uses the internals of `Engine` (run in the image on 2026-12-21, works).
- skysim must track any change to the protocol of `services/camera-node/pi_camera_node.py`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Hub shows skysim cameras "reconnecting" | Hub container uses `ws://127.0.0.1:600x` from the scene | Use `ws://skysim:600x`, e.g. the shared `infra/cameras/skysim-scene.json` (see "Network and DNS") |
| `Conflict ... container name "/skysim"` / port 6000 or 8090 in use | Another container or a native skysim has them | Stop it, with the owner's approval |
| Container `starting`, then `unhealthy` | A video is being made (the page shows how far it is), or VTK/EGL is starting | Wait. `docker compose --profile sim logs skysim` |
| Container restarts again and again | Wrong scenario name, a mistake in its file, or a video that cannot be written | The log names the cause ([Simulation scenarios](../running/simulation-scenarios.md#troubleshooting)) |
| Low fps per camera | CPU rendering (llvmpipe) | Use a recorded scenario, or more cores, fewer objects / cameras, lower `cameras.fps`. `LP_NUM_THREADS` only limits threads |
| `websockets.server connection rejected (426 Upgrade Required)` in the log | An HTTP client (browser, plain HTTP probe) opened a camera port | Harmless. Camera ports speak WebSocket only; use 8090 for HTTP |
| Config edit has no effect | Section is not live, or the scenario is recorded | `docker compose --profile sim restart skysim`, or **Generate the new video** on the page |

## Migration state

- Done. The container `skysim` belongs to the root project `custodes` and mounts `services/skysim/{config,scenes,output}` and `infra/cameras` (`docker inspect`, 2026-12-21). The container of the former compose project `skysim` no longer exists.
- The temporary, untracked symlink `simulator/skysim -> ../services/skysim` is still there. No container uses it any more. Removing it is the owner's call.
- **DESTRUCTIVE and approval-only:** `down -v`, `volume prune` and `system prune` are never needed here. skysim has no named volume.

## Known limitations

- `scenes/scene-1.json` camera URLs (`ws://127.0.0.1:600x`) do not fit a containerised hub; in Compose skysim uses the shared `infra/cameras/skysim-scene.json` instead (see above).
- Editing the shared scene after the hub has imported it updates skysim (on restart) but not the hub: the hub imports each file name once.
- Host ports are fixed to 6000-6003 in `compose.yaml`. A scene with more cameras or other ports needs a compose change.
- Live mode is CPU-heavy, and the image is large.
- An object wanders, flies straight or circles. It cannot follow a list of points.
- A recorded scenario loops, and its objects jump back to their start each time.
- The scene file has the shape of the hub's `GET /api/scenes/<id>/export` (`Scene.to_dict`): the top-level keys match and cameras are a uid-keyed object. Whether `scene-1.json` was literally downloaded from that route cannot be proven from the repo.

## Proposed (not implemented)

- Make the scene URLs fit the compose network, or document one canonical way to register skysim cameras in the hub. This is an open decision.

## Unverified

- Native run outside Docker.
- GPU rendering through the NVIDIA runtime.
- Recorded mode on the real host ports: only run in isolated copies so far. The container that runs today was created before it.
- `PATCH /api/cameras/<camera_id>` with a new `url` (read from code).
