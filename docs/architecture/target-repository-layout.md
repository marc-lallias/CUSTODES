---
type: architecture
status: current
confidence: verified
---
# Target repository layout (design of the 2026-11-01 reorganization)

This is the plan that was carried out. The record of what happened, including verification, is the
[Reorganization report](reorganization-report.md). The state before the change is in
[Repository inventory](repository-inventory.md) and [Service dependency map](service-dependency-map.md).

## Directory tree

```
CUSTODES/
├── AGENTS.md  CLAUDE.md  README.md  LICENSE
├── compose.yaml            whole application (replaces the four per-folder compose files)
├── compose.dev.yaml        development overlay (dashboard source mount, debug logging)
├── .env.example            every variable compose.yaml reads, with the hybrid-mode values
├── .gitignore
├── services/               one folder per independently built service
│   ├── camera-hub/         Dockerfile, app.py, sources/, static/, templates/, run.sh, tests/, README.md
│   ├── camera-node/        Dockerfile, pi_camera_node.py, camera.json, pose_mock_{1,2}.json, build_pi.sh, build_for_pi.sh
│   ├── hub-consumer/       Dockerfile, consumer.py, requirements.txt (new: the image could not build without it)
│   ├── dashboard/          Dockerfile (was build/Dockerfile), app.py, static/, templates/, default_load/, test/
│   ├── detector/           Dockerfile, detector/, config.yaml, tools/, tests/, viewer/, docs/, debug/, run_debug.sh
│   └── skysim/             Dockerfile, skysim/, config/, scenes/, tools/, output/
├── infra/
│   ├── cameras/            hub input: cameras.json + source_mp4/*.mp4 (also used by the mock nodes)
│   └── compose.isolated.yaml   overlay: run a throw-away copy of the stack next to a live one
├── tests/
│   ├── integration/        cross-service checks (node + hub + consumer)
│   └── smoke/              compose smoke test of the whole stack (isolated)
├── tools/
│   └── yolo-viewer/        developer viewer for one camera node (not a service)
├── research/               geometry library, notebooks, demos, loose notes (not services, not in Docker)
├── scripts/                repository-wide helpers (start-jupyter-notebook.sh)
├── archive/                delivery archives and a duplicate scene file, kept until someone decides to delete them
└── docs/                   this vault
```

There is **no `packages/`**. The code shared between services is copied, not imported (see [Duplicated code](code-copies.md)):
`protocol.py` in the hub and the detector, `hub_ws.py` in the detector's mock hub, `consumer.py`, `send_voxels.py`.
Turning these into a real package would change imports and Docker build contexts in three services. That is
proposed work, not part of this move.

## Old → new path mapping

| Old path | New path | How |
|---|---|---|
| `camera_service/service/hub/` | `services/camera-hub/` | per-file `git mv` |
| `camera_service/service/pi/` | `services/camera-node/` | per-file |
| `camera_service/service/build_pi.sh`, `build_for_pi.sh` | `services/camera-node/` | per-file |
| `camera_service/service/consumer/` | `services/hub-consumer/` | per-file |
| `camera_service/service/cameras/` | `infra/cameras/` | per-file |
| `camera_service/service/yolo-viewer/` | `tools/yolo-viewer/` | per-file |
| `camera_service/README.md` | `services/camera-hub/README.md` | per-file |
| `camera_service/test/{test_edge.py,test_tiles.py,test_orientation.py,test_dashboard.sh}` | `services/camera-hub/tests/` | per-file |
| `camera_service/test/{integration_test.sh,test_reconnect.py}` | `tests/integration/` | per-file |
| `camera_service/service/docker-compose.yml` | merged into `compose.yaml` | removed |
| `dashboard_service/service/` | `services/dashboard/` | per-file |
| `dashboard_service/service/build/Dockerfile` | `services/dashboard/Dockerfile` | per-file |
| `dashboard_service/service/build/docker-compose.yml` | merged into `compose.yaml` | removed |
| `detector/detection-service/` | `services/detector/` | **one directory rename** |
| `detector/detection-service/docker-compose.yml` | merged into `compose.yaml` | removed |
| `detector/detection-service/.env.example` | merged into `.env.example` | removed |
| `detector/run_debug.sh` | `services/detector/run_debug.sh` | per-file |
| `detector/detection-service.zip` | `archive/detection-service.zip` | per-file |
| `simulator/skysim/` | `services/skysim/` | **one directory rename** |
| `simulator/skysim/docker-compose.yml` | merged into `compose.yaml` | removed |
| `simulator/scene-1.json`, `simulator/simulator.zip` | `archive/` | per-file |
| `detection_service/`, `notebook/`, `demo/`, `markedown/`, `read_me/` | `research/<same name>/` | per-file |
| `start-jupyter-notebook.sh` | `scripts/start-jupyter-notebook.sh` | per-file |

**Why two ways of moving.** `git mv <directory>` performs one `rename(2)`: the directory keeps its inode and
takes **untracked** content (venvs, runtime data) along. Per-file `git mv` moves only tracked files and
leaves untracked content where it is. This was checked in a scratch repository before use.
- Per-file moves were used wherever venvs or runtime data sit next to the code, so that data stays put:
  `camera_service/service/hub/state/`, `dashboard_service/service/video_source/`, six `.venv/`, caches, pictures.
- One directory rename was used for `detector/detection-service` and `simulator/skysim`. Running containers
  (`detection-service-detector-1`, `skysim`) bind-mount files inside them. A rename keeps the mounted inodes, so
  those containers keep working. Neither tree holds untracked data except an empty, Docker-created `output/`.
- Two **temporary symlinks** keep the old paths resolvable for a container restart:
  `detector/detection-service → ../services/detector` and `simulator/skysim → ../services/skysim`.
  They can be removed once those two containers have been recreated from `compose.yaml`.

## Required Docker changes

| Area | Change | Reason |
|---|---|---|
| Root | new `compose.yaml` with all services; profiles `demo`, `sim`, `detector-demo` | one project, one network: services address each other by name |
| Hub | `.dockerignore` adds `state/`, `tests/`, `.env` | the old image baked local runtime state into `/app/state`; the new `tests/` folder must stay out of the image |
| Hub consumer | new `requirements.txt` | its Dockerfile copied a file that did not exist |
| Dashboard | Dockerfile moved to the service root; `.dockerignore` adds `video_source/`, `videos/`, `.env` | the `build/` context held no source |
| Detector | `network_mode: host` + `HUB_URL=ws://127.0.0.1:8765` replaced by the project network + `ws://hub:8765`; host mode reachable through `host.docker.internal` | no container-to-container traffic over localhost |
| Detector demo | stand-ins renamed `mock-hub` / `mock-dashboard`, dedicated `detector-demo` service, stand-in dashboard on host port 5001 | the old demo profile could not reach its stand-ins; port 5000 belongs to the real dashboard |
| Dashboard | `HUB_WS_URL` / `HUB_HTTP_URL` default to `ws://hub:8765` / `http://hub:8080` | same project network |
| All | `.dockerignore` gains `.env` where missing | keep secrets out of build contexts |

## Required application path changes

All changes below touch launch scripts, tests and documentation. **No application module import changed**: every
service tree keeps its internal layout.
- `services/camera-hub/run.sh`: cameras path `../cameras` → `../../infra/cameras`, plus a guard that refuses to start
  on an empty `state/` while the old local state still exists at `camera_service/service/hub/state/`.
- `services/camera-node/build_pi.sh`, `build_for_pi.sh`: build context `./pi` → the script's own folder.
- `services/detector/run_debug.sh`: paths relative to its new folder.
- `services/camera-hub/tests/*`, `tests/integration/*`: hard-coded `/home/claude/camera-service/...` → paths computed
  from the repository root.
- READMEs moved with their services: commands that cite old folders.

The per-file list, with evidence, is in the [Reorganization report](reorganization-report.md).

## Migration risks and how they are handled

| Risk | Handling |
|---|---|
| Running containers lose their bind-mounted files | directory renames keep the mounted inodes; temporary symlinks keep the old paths valid for a restart |
| Hub starts on an empty state volume | `hub-state` keeps the explicit name `camera-hub_hub-state` (overridable with `HUB_STATE_VOLUME`) |
| Local (native) hub starts on an empty `state/` | `run.sh` guard; moving the folder needs the owner's approval (exact command in the report) |
| Old and new containers clash (names, ports) | same `container_name`s and ports as before, so Compose refuses to start a duplicate rather than silently replacing it; stop the old project first (`docker compose -p <old project> stop`) |
| Verification touches live data | verification uses `infra/compose.isolated.yaml`: separate project name, no host ports, no fixed names, `custodes-isolated/*` image tags, tmpfs instead of volumes |
| Retagging images used by running containers | verification builds only `custodes-isolated/*` tags |
| `.gitignore` swallowing new files | its broad patterns (`*state*`, `*cache*`, `*pics*`) were kept and new names avoid them |

## Persistent volume strategy

| Data | Before | After | Moved? |
|---|---|---|---|
| Hub state (Docker) | named volume `camera-hub_hub-state` | the same volume, declared with `name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}` | no |
| Hub state (native `run.sh`) | `camera_service/service/hub/state/` | stays there until approved | no |
| Dashboard clips (native) | `dashboard_service/service/video_source/` | stays there | no |
| Dashboard clips (Docker) | `dashboard_service/service/build/videos/` (empty) | `services/dashboard/videos/` (created by Compose) | nothing to move |
| Detector debug | `detector/detection-service/debug/` | `services/detector/debug/` (same directory, renamed) | renamed with its tree |
| skysim output | `simulator/skysim/output/` (empty) | `services/skysim/output/` (same directory) | renamed with its tree |
| Consumer captures | `camera_service/service/captured/` (absent) | `services/hub-consumer/captured/` | nothing to move |

## Verification plan

1. `docker compose config` for every profile, and with `compose.dev.yaml` and `infra/compose.isolated.yaml`.
2. Build every image under `custodes-isolated/*`. Compare entrypoint, command, env, workdir, user, ports, health check
   and `/app` file list with the images built from the old layout.
3. Detector test suite on an exported copy of the tree: same result as the baseline (119 passed, 2 failed, 2 skipped).
4. Camera-hub tests that need no live service, after their paths are fixed.
5. Isolated full stack: hub health, hub → mock nodes, hub → skysim, dashboard → hub (WS + MJPEG proxy),
   detector → hub, detector → dashboard, consumer frames, named-volume and bind-mount targets.
6. Running containers untouched: still up, still healthy, mounts still readable.
7. Markdown links and cited source paths in the vault.
