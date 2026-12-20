---
type: service
status: current
confidence: verified
service_id: detector
compose_service: detector
image: detector:latest
source: services/detector/
updated: 2026-11-01
---
# Service: Detector (flying-object detection)

> Source lives in `services/detector/` since the 2026-11-01 reorganization (was `detector/detection-service/`, renamed as one directory). It runs from the root `compose.yaml` as service **`detector`**, on the project network rather than `network_mode: host`. Its stand-ins are in profile **`detector-demo`**. Background: [Reorganization report](../architecture/reorganization-report.md), [ADR 0001](../decisions/0001-single-root-compose-project.md).
>
> `research/detection_service/` (was `detection_service/`) is a **different, older geometry library**, not this service.

## Purpose

The detector subscribes to camera frames from the [camera hub](camera-hub.md) and detects motion per camera. It casts rays through a voxel grid of the scene and reports the voxels where several cameras agree. Results go to the [dashboard](dashboard.md) and/or to local files. It **listens on no port**: every connection is outgoing (`Dockerfile` comment, `detector/service.py` docstring).

## Internal architecture

All paths are relative to `services/detector/`. The pipeline, from the `detector/service.py` docstring:

```
hub --frames--> per-scene buffers --newest matching set--> detector --> outputs
```

| Part | Files / symbols | Role |
|---|---|---|
| CLI | `detector/__main__.py` — `main()`, `--config`, `--check` | Loads the config, then runs `DetectionService` |
| Config | `detector/config.py` — `load_config`, `_expand_env`, `container_hint`, `in_container` | One YAML file, strict keys, `${NAME:-default}` expansion |
| Service loop | `detector/service.py` — `DetectionService` | Hub reader, detection worker thread and outputs run side by side |
| Hub side | `detector/hub_client.py` (`HubClient`: session, reconnect, clock offset), `detector/hub_source.py`, `detector/protocol.py` | [Hub WebSocket API](../contracts/hub-websocket-api.md) client |
| Detection | `detector/motion.py`, `raycast.py`, `voxel_grid.py`, `detect.py` (`Detector`, `TickResult`), `coverage.py`, `tolerance.py`, `camera.py`, `snapshot.py` | Motion evidence → rays → voxels |
| Compute backend | `detector/backend.py` — `get_backend` | `numpy` (default) or `torch` |
| Outputs | `detector/outputs/base.py` (`register`, `OutputSink`; own queue + retry per sink), `dashboard.py` (`DashboardSink`, Socket.IO), `jsonl.py` (`JsonlSink`), `debug_dump.py` (`DebugSink`), `payload.py` | Sinks selected by `outputs:` / `debug:` in the config |
| Tools | `tools/mock_hub/` (simulated hub), `tools/mock_dashboard.py` (stand-in dashboard), `tools/demo.py`, `offline.py`, `synth.py`, `tolerance_sweep.py`, `scene_report.py`, `skysim_check.py`, `make_screenshots.py` | Development, demo and analysis |
| Debug viewer | `viewer/debug_viewer.py` (PyVista), `run_debug.sh` | Reads `.npz` snapshots |

## Entry points

| Mode | Command | Notes |
|---|---|---|
| Container | `ENTRYPOINT ["python", "-m", "detector"]`, `CMD ["--config", "/app/config.yaml"]` | Runs as user `detector` (uid 10001), `WORKDIR /app` (verified with `docker image inspect`) |
| Native | `python -m detector --config config.yaml` from `services/detector/` | |
| Config check | `python -m detector --config config.yaml --check` | Prints the resolved config and exits. Connects to nothing |
| Debug viewer | `services/detector/run_debug.sh` | Was `detector/run_debug.sh`. It now `cd`s to its own folder, so it works from any directory. It runs `pip install -r requirements-viewer.txt`, then `python viewer/debug_viewer.py --file debug/latest.npz` |

## Dependencies

- **Other services:** the [camera hub](camera-hub.md) (frames) and the [dashboard](dashboard.md) (Socket.IO output). Neither has to be up at start:
  - Hub: reconnect backoff from `hub.reconnect_min_s` (1 s) to `hub.reconnect_max_s` (30 s). The detector subscribes again on every connection and re-lists on every `registry_event` (`config.yaml`, `detector/hub_client.py`).
  - Dashboard: the Socket.IO output retries from `retry_s` 1 s, doubling to 30 s (`detector/outputs/base.py:47,104-134`). A slow or absent dashboard does not slow detection.
  - Compose declares `depends_on: hub: condition: service_started`. It only orders the start; there is no dependency on `dashboard`. See [Startup dependencies](../architecture/startup-dependencies.md).
- **Python:** `requirements.txt`: `numpy>=1.26`, `pillow>=10.0`, `pyyaml>=6.0`, `websockets>=12.0`, `python-socketio[asyncio_client]>=5.8`. Optional files: `requirements-torch.txt` (`torch>=2.1`), `requirements-viewer.txt` (`pyvista>=0.43`), `requirements-dev.txt` (adds pytest, `python-socketio[client]`, matplotlib).

## Contracts

| Direction | Other side | Contract | Evidence |
|---|---|---|---|
| Out (WS client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md): `list`, `subscribe` (`cameras` from `hub.cameras`, `payload: "jpeg"`, `fps` = `hub.max_fps` if set), `ping`. Scenes are filtered client-side by `hub.scenes` (`service.py:_on_state`) | `detector/hub_client.py:90-143`, `detector/service.py:249-257` |
| In (frames) | Hub | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `detector/protocol.py` |
| Out (Socket.IO client) | [Dashboard](dashboard.md) | [Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md) | `detector/outputs/dashboard.py` |
| Out (files) | Debug viewer | `.npz` snapshots in `debug/` | `detector/outputs/debug_dump.py` |

Flow: [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md).

## Configuration and environment variables

The main configuration is **`services/detector/config.yaml`**. It is read **once at start**; after editing it, run `docker compose up -d --force-recreate detector`. Every key is optional, unknown keys are errors, and `${NAME}` / `${NAME:-default}` are expanded from the environment (an empty variable also takes the default; comment lines are not expanded). Keys that matter for operations:

| Key | Committed value | Meaning |
|---|---|---|
| `hub.url` | `${HUB_URL:-ws://localhost:8765}` | Hub address |
| `outputs[0].url` (type `dashboard`) | `${DASHBOARD_URL:-http://localhost:5000}` | Dashboard address |
| `hub.scenes` | `[simu-11]` (since 2026-12-20; was `"*"`) | Scenes the detector processes |
| `outputs[0].scene` | `simu-11` (since 2026-12-20; was `null` = first scene seen) | The one scene sent to the dashboard. With `null` and several hub scenes, the first scene seen can be the wrong one: the log then says `not sending <scene>` |
| `outputs[0].channels` | `[voxels, info]` | `info` → `detector_info`, which the dashboard ignores |
| `outputs[0].cell_m` | `10.0` | Must match the dashboard's `VOXEL_CELL_M` / `CELL_M` |
| `hub.reconnect_min_s` / `reconnect_max_s` | `1` / `30` | Reconnect backoff |
| `backend` / `device` | `numpy` / `auto` | `torch` needs an image built with `TORCH=cpu` or `cuda` |
| `debug.enabled` / `debug.dump_dir` | **`true`** / `debug` | Writes snapshots for the viewer. The code default is `false` (see Tests) |
| `log.level` | `INFO` | |

Environment variables:

| Variable | Kind | Default | Notes |
|---|---|---|---|
| `HUB_URL` | runtime env | compose: `${HUB_URL:-ws://hub:8765}`; native: `ws://localhost:8765` (from `config.yaml`) | Wins over the `${HUB_URL:-...}` default in the file |
| `DASHBOARD_URL` | runtime env | compose: `${DASHBOARD_URL:-http://dashboard:5000}`; native: `http://localhost:5000` | Same rule |
| `DETECTOR_CONFIG` | runtime env | `config.yaml` | Default of `--config` only (`detector/__main__.py`, `main()`). The image `CMD` always passes `--config /app/config.yaml`, so it has no effect in the container unless the command is overridden (read from code) |
| `TORCH` | **build arg** | `${TORCH:-none}` in compose (`none` \| `cpu` \| `cuda`) | Needs a rebuild: `docker compose build detector` |

`HUB_URL`, `DASHBOARD_URL` and `TORCH` are optional and documented in the root `.env.example` (`DETECTOR_CONFIG` is not). Copy it to `.env` next to `compose.yaml` (`.env` is git-ignored).

## Ports

None. The image declares no `EXPOSE` (`ExposedPorts` is null) and compose has no `ports:` for `detector` or `detector-demo`. Only the stand-in `mock-dashboard` publishes a port (`${MOCK_DASHBOARD_PORT:-5001}:5000`).

## Network and DNS: the change from host networking

**Before (old `detector/detection-service/docker-compose.yml`, removed; still visible in the running old container):**

- `network_mode: host`, `HUB_URL` default `ws://127.0.0.1:8765`, `DASHBOARD_URL` default `http://dashboard:5000`.
- On the host network the name `dashboard` does not resolve, so the dashboard output could never connect. On 2026-11-01 the still-running old container `detection-service-detector-1` logged exactly that: `Cannot connect to host dashboard:5000 ... [Temporary failure in name resolution]`. It also logged `ConnectionRefusedError ... ('127.0.0.1', 8765)` while no hub was listening on the host.

**Now (`compose.yaml`):**

- The detector is on the project network `custodes_default` and reaches its peers by service name: `ws://hub:8765` and `http://dashboard:5000`. The smoke test verified both ("connected to hub ws://hub:8765", "output dashboard ready").
- `extra_hosts: host.docker.internal:host-gateway` covers a hub and/or dashboard that run **natively on the Docker host**. Put `HUB_URL=ws://host.docker.internal:8765` / `DASHBOARD_URL=http://host.docker.internal:5000` in `.env` and start the detector alone: `docker compose up -d --no-deps detector`.
- Never use `localhost` / `127.0.0.1` in these variables inside a container. If a connection to such an address fails, the detector logs a one-time `hint:` (`container_hint` in `detector/config.py`, tested by `tests/test_container_hint.py`).
- Peers on another machine: use their IP, for example `ws://192.168.1.10:8765` (`.env.example`).

## Volumes and bind mounts

| Service | Mount | Mode | Purpose |
|---|---|---|---|
| `detector` | `./services/detector/config.yaml` → `/app/config.yaml` | read-only, single file | The config |
| `detector` | `./services/detector/debug` → `/app/debug` | read-write | Snapshots (`latest.npz`) while `debug.enabled: true` |
| `detector-demo` | `./services/detector/config.yaml` → `/app/config.yaml` | read-only | Same config. **No** debug mount: snapshots stay inside the container |
| isolated overlay | `/app/debug` | tmpfs | `infra/compose.isolated.yaml` replaces the debug bind mount |

- The container runs as uid 10001, so the bind-mounted `debug/` folder must be writable by that uid. Otherwise the log says `cannot write to ... Fix: ...` (`detector/outputs/debug_dump.py`). The service README gives `mkdir -p debug && sudo chown 10001 debug`. Today the folder is owned by uid 10001, because the renamed directory kept its owner.
- `services/detector/debug/latest.npz` is a **tracked** file (committed as `detector/detection-service/debug/latest.npz`). Any running detector with debug enabled rewrites it, so Git shows it as modified. The old container is doing this right now through the renamed directory.

## External hardware and software

- **CPU only by default** (`TORCH=none`, `backend: numpy`).
- **Optional GPU.** This path was not verified:
  1. Build with `TORCH=cuda` (Dockerfile: `pip install torch`). `TORCH=cpu` installs CPU wheels from `https://download.pytorch.org/whl/cpu`.
  2. Set `backend: torch` (and `device: cuda` or `auto`) in `config.yaml`.
  3. Uncomment the `deploy.resources.reservations.devices` block (`driver: nvidia`) in `compose.yaml`.
  4. The host needs an NVIDIA driver and the NVIDIA container runtime. This is inferred from the Dockerfile comment "run with --gpus all" and was not verified.
- The debug viewer needs a machine with a display and PyVista (`requirements-viewer.txt`).

## Docker build

- `services/detector/Dockerfile` is multi-stage on `python:3.12-slim`:
  - `runtime` is the service.
  - `demo` is `runtime` plus `tools/`.
  - The last unnamed stage equals `runtime`, so `docker build .` without `--target` gives the plain service.
- `.dockerignore` excludes `debug`, `docs`, `tests`, `viewer`, `*.npz`, `*.jsonl`, `.env`.
- Compose:
  - `detector`: `target: runtime`, `args: TORCH: ${TORCH:-none}`, image `detector:latest`.
  - `mock-hub` and `mock-dashboard`: `target: demo`, image `detector-demo:latest`.
  - `detector-demo`: `target: runtime`, image `detector:latest`, **no `TORCH` arg**.
- Commands from the repository root: `docker compose build detector`; `TORCH=cpu docker compose build detector`; `docker compose --profile detector-demo build mock-hub mock-dashboard detector-demo`.
- Caution (inferred from `compose.yaml`, not tested): `detector` and `detector-demo` share the tag `detector:latest`, and the `detector-demo` build has no `TORCH` arg (Dockerfile default `none`). Building `detector-demo` can therefore retag `detector:latest` as a NumPy-only image after you built a `TORCH=cuda` one. Rebuild `detector` afterwards if you use torch.
- More: [Dockerfiles](../operations/dockerfiles.md).

## Standalone startup

From the repository root. See also [Startup scenarios](../operations/startup-scenarios.md) and [Docker commands](../operations/docker-commands.md).

```bash
docker compose up -d --build detector            # detector + hub (depends_on); dashboard is NOT started
docker compose up -d --build detector dashboard  # detector, dashboard and hub
docker compose up -d --no-deps detector          # detector only; peers from HUB_URL / DASHBOARD_URL in .env
docker compose up -d --force-recreate detector   # re-read config.yaml after editing it
docker compose run --rm --no-deps detector --check   # what the container would read; starts nothing
docker compose logs -f detector
```

### Profile `detector-demo` (no cameras needed)

```bash
docker compose --profile detector-demo up --build detector-demo
# stand-in dashboard: http://localhost:5001  (MOCK_DASHBOARD_PORT)
```

| Service | Image | What runs | Address on the network |
|---|---|---|---|
| `mock-hub` | `detector-demo:latest` | `python tools/mock_hub/run.py --host 0.0.0.0` (defaults: port 8765, 4 cameras, 10 fps) | `ws://mock-hub:8765` |
| `mock-dashboard` | `detector-demo:latest` | `python tools/mock_dashboard.py --host 0.0.0.0 --demo-scene` (port 5000) | `http://mock-dashboard:5000`, host `5001` |
| `detector-demo` | `detector:latest` | The real service with `HUB_URL=ws://mock-hub:8765`, `DASHBOARD_URL=http://mock-dashboard:5000` | — |

None of the three has a restart policy. Why the profile changed:

- In the old detector compose file, the stand-ins were services `hub` and `dashboard` in profile **`demo`** on network `cameras`. The host-network detector could not reach them, so that demo did not work as written.
- In the root project, profile **`demo` now means the example hub consumer** ([hub-consumer-example](hub-consumer-example.md)), not the detector stand-ins.
- The stand-in dashboard moved to host port 5001 because the real dashboard owns 5000.

### Native

From `services/detector/`. The old venv in `detector/.venv` cannot be relocated, so create a new one:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m detector --config config.yaml --check
python -m detector --config config.yaml           # hub ws://localhost:8765, dashboard http://localhost:5000
pip install -r requirements-dev.txt && python -m tools.demo --seconds 20   # simulated hub + stand-in dashboard
./run_debug.sh                                    # debug viewer on debug/latest.npz (pip-installs into the active env)
```

## Tests and health verification

- **Health:** there is no Docker `HEALTHCHECK` and no port. Check the log lines `connected to hub <url>: N camera(s), M scene(s)` (`detector/hub_client.py:87`) and `output dashboard ready` (`detector/outputs/base.py:110`): `docker compose logs detector | grep -E "connected to hub|output dashboard ready"`.
- **Unit and integration suite:** `python -m pytest` in `services/detector/` (`pytest.ini`: `testpaths = tests`, `-q`). Results on 2026-11-01 (exported copy, scratch venv):

  | When | Passed | Failed | Skipped |
  |---|---|---|---|
  | Before the move | 119 | 2 | 2 |
  | After the move | 119 | 2 (the same) | 2 |

  Both failures predate the move:
  - `tests/test_config.py::test_the_shipped_file_is_the_defaults`: it expects `debug.enabled is False`, but the committed `config.yaml` has `true`.
  - `tests/test_integration.py::test_the_service_only_talks_to_the_hub_and_the_dashboard`: an IPv6 bind to `::1` seen by the network guard on this machine.

  The service README still says "123 pass".
- **Run the suite on a copy:** `tests/test_integration.py:68` rewrites the tracked file `services/detector/docs/consumer_output.txt`.
- **Compose smoke test** (`tests/smoke/compose-smoke.sh`, isolated copy): the detector sees `/app/config.yaml` as a file; "connected to hub ws://hub:8765"; "output dashboard ready"; `detector-demo` connected to `ws://mock-hub:8765` and its dashboard output was ready. See [Testing](../operations/testing.md).
- `--check` from `services/detector/` read `services/detector/config.yaml` natively (verified).
- Copies of other services' code inside this service: `tests/consumer.py` (= hub `consumer.py`), `tests/send_voxels.py` (= `services/dashboard/send_voxels.py`), `tools/mock_hub/hub_ws.py` (= hub `hub_ws.py`, SHA-256 pinned), `detector/protocol.py` (= hub `protocol.py`). See [Duplicated code](../architecture/code-copies.md). Breaking changes affect the dashboard voxel handler and these copies.

## Troubleshooting

| Symptom (log) | Cause | Fix |
|---|---|---|
| `ConnectionRefusedError ... 127.0.0.1:8765` + `hint:` | `localhost` inside a container | Use `ws://hub:8765` (compose) or `ws://host.docker.internal:8765` (hub on host) |
| `Cannot connect to host dashboard:5000 ... name resolution` | Container not on the project network (for example the old `network_mode: host` container), or the dashboard is in another project | Run from the root `compose.yaml`, or set `DASHBOARD_URL` to a reachable address |
| Edited `config.yaml`, nothing changed | Read once at start, or `HUB_URL` / `DASHBOARD_URL` env wins over the `${...:-...}` default | `docker compose up -d --force-recreate detector`; use `--check` to see the effective values |
| `cannot write to /app/debug ... Fix: ...` | Bind-mounted `debug/` not writable by uid 10001 | `sudo chown 10001 services/detector/debug` (owner's decision), or set `debug.enabled: false` |
| Two detectors subscribe to the hub | The old host-network container `detection-service-detector-1` is still running. It has no `container_name`, so nothing stops a second detector from starting. Once a hub publishes host port 8765, the old container connects to it as well (inferred) | Stop the old project with the owner's approval (see below) |
| `backend: torch` fails to start | Image built with `TORCH=none` | `TORCH=cuda docker compose build detector` (or `cpu`) |

## Migration state: old container and symlink

- `detection-service-detector-1` (compose project `detection-service`, image `detector:latest` from 2026-10-07, `network_mode: host`, `restart: unless-stopped`) is still running and has never been restarted (StartedAt `2026-11-01T12:31:55Z`, RestartCount 0).
- It bind-mounts `/home/ml/Git/CUSTODES/detector/detection-service/config.yaml` and `.../debug`. The directory was renamed as a whole, so the container keeps working. The **temporary, untracked symlink** `detector/detection-service -> ../services/detector` keeps the old paths valid if Docker restarts the container.
- To switch over (needs the owner's approval, nothing was stopped):
  1. `docker compose -p detection-service stop` (or `down`, **without `-v`**). This works without the old compose file, because Compose finds the containers by label.
  2. `docker compose up -d detector` from the repository root.
  3. Remove the symlink afterwards.
- **DESTRUCTIVE and approval-only:** `down -v`, `volume prune` and `system prune` are never part of this procedure.

## Known limitations

- The committed `config.yaml` has `debug.enabled: true`, which writes snapshots continuously and makes `test_config` fail. Whether that is intended for production is Unknown.
- The README and old compose comments reference `INTEGRATION.md`; the file is not in the repository.
- The `info` channel (`detector_info`) and `detection_update` are sent but ignored by the dashboard (see [Dashboard](dashboard.md)).
- `debug/latest.npz` is tracked by Git but rewritten at runtime.

## Proposed (not implemented)

- Nothing beyond the GPU block, which is commented out in `compose.yaml`. Deciding whether `debug.enabled` should default to `false` is open (see [Documentation audit findings](../tasks/documentation-audit-findings.md)).

## Unverified

- GPU and torch builds (`TORCH=cpu|cuda`) and the NVIDIA runtime.
- The real stack on host ports with the real hub-state volume.
- That the old host-network container would actually connect to a newly published hub port 8765 (inferred).
- `DETECTOR_CONFIG` having no effect inside the image (read from code, not run).
