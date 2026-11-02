---
type: architecture
status: current
confidence: verified
date: 2026-11-01
---
# Reorganization report (2026-11-01)

The repository was reorganized from four independent folders, each with its own Compose project, into one modular
layout with a single root `compose.yaml`. **Nothing was committed.** The changes are in the working tree and the index
of branch `obsidian`, ready for review. The design is in [Target repository layout](target-repository-layout.md). The
state before is in [Repository inventory](repository-inventory.md) and [Service dependency map](service-dependency-map.md).

## Original structure → new structure

| Before | After |
|---|---|
| `camera_service/service/{hub,pi,consumer,cameras,yolo-viewer}`, `camera_service/test`, `camera_service/README.md` | `services/camera-hub` (+ `tests/`, `README.md`), `services/camera-node`, `services/hub-consumer`, `infra/cameras`, `tools/yolo-viewer`, `tests/integration` |
| `dashboard_service/service` (Dockerfile in `build/`) | `services/dashboard` (Dockerfile at its root) |
| `detector/detection-service`, `detector/run_debug.sh` | `services/detector` (incl. `run_debug.sh`) |
| `simulator/skysim` | `services/skysim` |
| `detection_service`, `notebook`, `demo`, `markedown`, `read_me` | `research/<same names>` |
| `start-jupyter-notebook.sh` | `scripts/start-jupyter-notebook.sh` |
| `detector/detection-service.zip`, `simulator/simulator.zip`, `simulator/scene-1.json` | `archive/` |
| 4 × `docker-compose.yml`, 1 × `.env.example` (detector) | root `compose.yaml`, `compose.dev.yaml`, `.env.example`, `infra/compose.isolated.yaml` |

## Major changes

- **Moves:** 241 tracked files moved with `git mv`, all staged as pure renames (R100), so history is kept.
  - Per-file moves wherever venvs or runtime data sit next to the code, so that data stayed at the old paths.
  - A **single directory rename** for `detector/detection-service` and `simulator/skysim`, because running containers mount them (see below).
- **Removed (staged), content merged into the root files:** `camera_service/service/docker-compose.yml`,
  `dashboard_service/service/build/docker-compose.yml`, `detector/detection-service/docker-compose.yml`,
  `detector/detection-service/.env.example`, `simulator/skysim/docker-compose.yml`. Each was confirmed byte-identical to `HEAD`
  before removal.
- **New files:**
  - root: `compose.yaml`, `compose.dev.yaml`, `.env.example`, `README.md`
  - `infra/compose.isolated.yaml`
  - `tests/smoke/compose-smoke.sh`
  - `services/hub-consumer/requirements.txt` (`websockets==17.0.1`)
- **Path fixes caused by the move** (no application module import changed):
  - `services/camera-hub/run.sh`: cameras now in `../../infra/cameras`, plus a legacy-state guard.
  - `services/camera-node/build_pi.sh`, `build_for_pi.sh`: context = the script's own folder, shebang added.
  - `services/detector/run_debug.sh`: runs from its own folder.
  - `scripts/start-jupyter-notebook.sh`: changes to the repository root first, so it serves the same tree as before.
  - The six relocated camera tests: hard-coded `/home/claude/camera-service/...` paths replaced by paths computed from each file.
- **Service READMEs** (`services/{camera-hub,dashboard,detector,skysim}/README.md`) and two comments (`services/dashboard/config.py`,
  `services/camera-node/Dockerfile`): paths and compose commands updated, nothing else.
- **`.gitignore`:** added `.env`, `research/notebook/*.png`, `services/hub-consumer/captured/`, `services/skysim/output/`,
  `services/dashboard/videos/`. The broad old patterns were kept.

## Docker changes

| Item | Change | Why |
|---|---|---|
| `compose.yaml` (new) | all services in project `custodes`; profiles `demo` (consumer), `sim` (skysim), `detector-demo` (stand-ins) | one network, service-name DNS, one command for the whole stack |
| hub | build `./services/camera-hub`; mounts `./infra/cameras`; named volume kept (below) | new paths |
| dashboard | service `web` → `dashboard` (container `custo-web` kept); hub as `ws://hub:8765` / `http://hub:8080`; Dockerfile at the service root | the detector addresses it as `dashboard`; the old `build/` context had no source |
| detector | `network_mode: host` + `ws://127.0.0.1:8765` → project network + `ws://hub:8765`; `host.docker.internal` for host-run peers | no container-to-container traffic through localhost |
| detector demo | `mock-hub`, `mock-dashboard` (host port 5001), `detector-demo` | the old demo profile could not reach its stand-ins |
| `.dockerignore` | hub `+ state/ tests/ .env`; dashboard `+ video_source/ videos/ .env`; consumer `+ .env captured/`; node, detector, skysim `+ .env` | the old hub image had baked 696 files of local state into `/app/state`; keep data and secrets out |
| Dockerfiles | contents unchanged except the dashboard's location and one comment | — |
| `compose.dev.yaml` (new) | dashboard source mount (the old commented "DEV" mount), `PYTHONDONTWRITEBYTECODE`, debug log levels | development |
| `infra/compose.isolated.yaml` (new) | throw-away copy: no host ports, no fixed names, `custodes-isolated/*` tags, tmpfs | safe verification next to a live deployment |

Details: [Dockerfiles](../operations/dockerfiles.md) · [Compose architecture](../operations/docker-compose-architecture.md) · [ADR 0001](../decisions/0001-single-root-compose-project.md).

## Volume and data preservation

| Data | Handling | Evidence |
|---|---|---|
| Docker volume `camera-hub_hub-state` (hub scenes, tile cache) | **kept**: `volumes.hub-state.name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}`. Never mounted or read during verification | `docker compose config` resolves it; a probe volume owned by another project was reused with its data intact. Compose prints a **non-fatal** warning: `volume "camera-hub_hub-state" already exists but was created for project "camera-hub" (expected "custodes"). Use external: true to use an existing volume` |
| `camera_service/service/hub/state/` (32 MB, native hub state) | **not moved**; `run.sh` refuses to start on an empty `state/` while it exists | guard tested: exits 1 with the `mv` command |
| `dashboard_service/service/video_source/` (39 MB) | **not moved** | — |
| six `.venv/` | **not moved** (venvs are not relocatable) | — |
| caches, pictures, `__pycache__` | **not moved** | — |
| `detector/detection-service/debug/` (tracked `latest.npz`, owned by uid 10001) | renamed with its tree → `services/detector/debug/` | same inode |
| `simulator/skysim/output/` (empty) | renamed with its tree → `services/skysim/output/` | same inode |

### The deployment that was running

`skysim` (project `skysim`) and `detection-service-detector-1` (project `detection-service`) were running from the old
folders and bind-mount files inside them. They were **not stopped**:
- Both trees were moved with one `rename(2)` each, so the mounted inodes stayed valid. This was tested beforehand on a
  throw-away container: the files are visible live after the rename.
- Two untracked symlinks, `detector/detection-service → ../services/detector` and `simulator/skysim → ../services/skysim`,
  keep the old mount sources valid if Docker restarts the containers. Tested: a restart through a symlink works for both
  directory and single-file mounts.
- After all verification: StartedAt `2026-11-01T12:31:55Z`, RestartCount 0, skysim healthy, `/api/state` 200.

## Verification results

| Check | Result |
|---|---|
| `docker compose config -q`: default, `demo`, `sim`, `detector-demo`, all profiles, `+ compose.dev.yaml`, `+ infra/compose.isolated.yaml` | all OK |
| Bind-mount sources | all exist; single-file mounts are files; output folders pre-created, user-owned |
| Image builds (`custodes-isolated/*` tags) | all 7 build (54 s); **`hub-consumer` builds for the first time** |
| New images vs the user's existing images | Entrypoint, Cmd, WorkingDir, User, ExposedPorts, Healthcheck **identical** for hub, node, dashboard, detector, skysim. Env differs only in the base image's `PYTHON_VERSION` patch. `/app` identical for node, detector, skysim. Hub identical minus the baked `state/`. Dashboard newer code than the July image. `/app` contents byte-identical to the moved folders |
| Detector tests (`python -m pytest`, exported copy) | before: 119 passed, 2 failed, 2 skipped. After: **the same** 119 / 2 / 2. Both failures predate the move (`test_config` vs committed `debug.enabled: true`; an IPv6 `::1` bind seen by `test_integration`'s network guard) |
| `tests/integration/test_reconnect.py` | **12/12** (was not runnable before) |
| `services/camera-hub/tests/test_edge.py` | runs; 13/19. The 6 failures need cameras `camera_1`/`camera_3`, which the committed descriptor does not define (pre-existing) |
| `services/camera-hub/tests/test_dashboard.sh` | runs; console, assets, API endpoints and the three map renders return 200. The `camera_1` checks fail as above |
| `tests/integration/integration_test.sh` | runs; node + hub + consumer from the new paths, about 180 frames per camera to the consumer. Its `POST /api/cameras` step gets 405 (no such route; pre-existing) |
| `test_tiles.py`, `test_orientation.py` | `ImportError: geo.CameraConfig`, a name that no longer exists (pre-existing, not fixed) |
| `tests/smoke/compose-smoke.sh` (isolated, all profiles) | **27/27**: hub healthy; mounts; hub → `pi-mock-1`/`pi-mock-2`/`skysim` by name; live frames (`sensor_corrected`) from cameras added over REST; dashboard ↔ hub (WS + snapshot proxy); detector → hub and → dashboard; consumer frames; skysim viewer; detector-demo against stand-ins |
| `compose.dev.yaml` (isolated) | source mount live, `GET /` 200 |
| Native runs from new folders | dashboard `GET /` 200 + `default_load/` auto-load; `python -m detector --check`; `run.sh` guard |

**Not verified:**
- the real stack on host ports with the real volume (that would write the persistent hub state, and the `sim` profile would clash with the live `skysim`);
- a real Raspberry Pi;
- `TORCH=cpu|cuda` builds;
- the YOLO viewer;
- the research code and notebooks.

## Incidents during the work (all corrected)

| What happened | Effect | Correction |
|---|---|---|
| The first baseline test run (in the repo) rewrote the tracked `services/detector/docs/consumer_output.txt` (by design of `test_integration.py:68`) | one tracked file modified | restored with `git restore`; all later test runs used an exported copy |
| An empty-directory cleanup removed five **empty** `.venv/include/python3.12` folders (a `find -depth`/`-prune` mistake) | no file lost | recreated immediately with the same mode (775, `ml:ml`); venv interpreters checked |
| `docker compose -p <old project> --dry-run stop` was used to check that the old projects stay manageable | nothing stopped (dry run only); containers still `Up`, RestartCount 0 | not repeated |
| A `pkill -f` pattern matched my own shell twice | only that shell ended | no other process was affected; ports re-checked free |
| A `git add -N . && git reset` used for counting unstaged the `git mv` renames | index only; no file content touched | the index was rebuilt to the exact previous state (241 R100 + 5 D staged) |

## Remaining issues and approvals needed

| Item | Needs | Command (from the repository root) |
|---|---|---|
| Cut the running deployment over to the root project | owner approval: stops `skysim` and `detection-service-detector-1` | `docker compose -p skysim stop && docker compose -p detection-service stop`, then `docker compose --profile sim up -d skysim` and `docker compose up -d detector` (the latter also starts the hub; see [Startup scenarios](../operations/startup-scenarios.md) for the hybrid variant). Then remove the old stopped containers (`docker compose -p skysim down`, `docker compose -p detection-service down`, **without `-v`**) and the two symlinks |
| Move the native hub state | owner approval (moves user data) | `mv camera_service/service/hub/state services/camera-hub/state` |
| Move the dashboard clips | owner approval | `mv dashboard_service/service/video_source services/dashboard/video_source` |
| Recreate venvs in the new folders | owner choice | e.g. `python3 -m venv services/dashboard/.venv && services/dashboard/.venv/bin/pip install -r services/dashboard/requirements.txt` |
| Delete the old folders once emptied | owner approval | `camera_service/`, `dashboard_service/`, `detection_service/`, `notebook/` still hold venvs, caches, data and `__pycache__`; `detector/` holds `.venv` + symlink; `simulator/` holds the symlink |
| Commit | owner authorization | not done |
| Pre-existing defects, unchanged | decisions | listed in [Documentation audit findings](../tasks/documentation-audit-findings.md): `render_scene_html.py` imports a missing `vendor/`; two tests import a missing `geo.CameraConfig`; tests expect `camera_1`/`camera_3`; `POST /api/cameras` in `integration_test.sh`; the dashboard ignores `detector_info`; `config.yaml` ships `debug.enabled: true` |
| Verification artefacts | owner choice | images `custodes-isolated/*` (~4.3 GB of tags, mostly shared layers) can be removed with `docker image rm custodes-isolated/<name>:latest`; `/tmp/state`, `/tmp/hub.log` etc. were left by the camera test scripts |

Related: [Docker development](../operations/docker-development.md) · [Startup scenarios](../operations/startup-scenarios.md) ·
[Docker commands](../operations/docker-commands.md) · [Startup dependencies](startup-dependencies.md).
