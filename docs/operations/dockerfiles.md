---
type: operations
status: current
confidence: verified
---
# Dockerfiles

The repository has **six Dockerfiles**, one at the root of each folder under `services/`. The root `compose.yaml` builds all of them. Each service folder is its own build context. This note covers each Dockerfile instruction by instruction: what it does, why it is there (quoting the Dockerfile's own comments where they exist), what `.dockerignore` keeps out, and what the container needs at run time. How the services fit together (network, profiles, volumes, startup order) is covered in [Docker Compose architecture](docker-compose-architecture.md).

Confidence levels: facts marked *verified* were checked against the files, `docker compose config` and `docker image inspect` on 2026-11-01. Facts marked *inferred* are read from the code and were not exercised. Facts marked *Unverified* are open.

## Overview

| Dockerfile | Compose service(s) | Image tag (compose) | Build context (compose) | Base image (Debian/Ubuntu release seen in the 2026-11-01 build) | Stages | Runs as | EXPOSE | HEALTHCHECK | Size (2026-11-01 build) | Service note |
|---|---|---|---|---|---|---|---|---|---|---|
| `services/camera-hub/Dockerfile` | `hub` | `camera-hub:latest` | `./services/camera-hub` | `python:3.12-slim-bookworm` (bookworm) | 1 | root | 8080, 8765 | `curl /api/health` | 1.41 GB | [camera-hub](../services/camera-hub.md) |
| `services/camera-node/Dockerfile` | `pi-mock-1`, `pi-mock-2` | `camera-node:latest` | `./services/camera-node` | `python:3.11-slim-bookworm` (bookworm) | 1 | root | 8000 | none | 591 MB | [camera-node](../services/camera-node.md) |
| `services/hub-consumer/Dockerfile` | `consumer` (profile `demo`) | `hub-consumer:latest` | `./services/hub-consumer` | `python:3.12-slim-bookworm` (bookworm) | 1 | root | none | none | 133 MB | [hub-consumer-example](../services/hub-consumer-example.md) |
| `services/dashboard/Dockerfile` | `dashboard` | `custo-web:latest` | `./services/dashboard` | `python:3.11-slim` (trixie) | 1 | root | 5000 | none | 264 MB | [dashboard](../services/dashboard.md) |
| `services/detector/Dockerfile` | `detector`, `detector-demo` (target `runtime`); `mock-hub`, `mock-dashboard` (target `demo`) | `detector:latest`, `detector-demo:latest` | `./services/detector` | `python:3.12-slim` (trixie) | `runtime`, `demo`, final unnamed | uid 10001 `detector` | none | none | 230 MB each | [detector](../services/detector.md) |
| `services/skysim/Dockerfile` | `skysim` (profile `sim`) | `skysim:latest` | `./services/skysim` | `ubuntu:24.04` | 1 | root | 6000-6003, 8090 | `python urllib /api/state` | 1.48 GB | [skysim](../services/skysim.md) |

Evidence: the Dockerfiles; `compose.yaml` (`build:`, `image:`, `profiles:`). The resolved contexts come from `docker compose --profile '*' config --format json`, which turns every context into `<repo>/services/<name>` with `dockerfile: Dockerfile`. The Debian release comes from `docker image history custodes-isolated/<name>:latest`. Entrypoint, Cmd, User, ExposedPorts and Healthcheck come from `docker image inspect custodes-isolated/<name>:latest`. The sizes come from the verification build.

### Patterns shared by most images

- **Dependencies before code.** `COPY requirements.txt .` and `pip install` come before the source `COPY`. A source edit then reuses the cached dependency layer. The hub's comment says why: "Dependencies first, so editing the service does not reinstall VTK every build." The dashboard's says: "Install dependencies first for better layer caching."
- **No pip/apt caches in layers.** Builds use `pip install --no-cache-dir`, or `PIP_NO_CACHE_DIR=1` in the detector and skysim. The apt lists are removed with `rm -rf /var/lib/apt/lists/*`.
- **`PYTHONUNBUFFERED=1`** in every image except the dashboard, so logs show up in `docker compose logs` at once.
- **Floating base tags.** No base image is pinned by digest, so a rebuild picks up base-image patch releases. This is visible in the equivalence check below (different `PYTHON_VERSION`). The images also mix Debian releases: the `-bookworm` tags stay on bookworm, while plain `python:3.11-slim` and `python:3.12-slim` resolved to trixie in the 2026-11-01 build.
- **Dependency pinning differs per service.** The hub (`requirements.txt`, exact `==` pins) and the consumer (`websockets==17.0.1`) are pinned. The dashboard, detector and skysim use `>=` ranges. The camera node is unpinned on purpose, so the Pi can pick whatever arm64 wheel exists (see the comments in `services/camera-node/requirements.txt`).
- **Only the detector drops root.** Every other image runs as root (no `USER`), so files these containers write into bind mounts are owned by root on the host. `services/skysim/output/` is owned by root today (observed with `ls -l`).

---

## camera-hub: `services/camera-hub/Dockerfile`

- **Used by:** compose service `hub` (container `camera-hub`, image `camera-hub:latest`), with `build: ./services/camera-hub`.
- **Base:** `python:3.12-slim-bookworm`. The comment explains: "Python 3.12 to match the versions pinned in requirements.txt, which is what the service was tested against." The same comment says the camera node stays on 3.11 on purpose. It still calls that file `pi/Dockerfile`, a stale path that now means `services/camera-node/Dockerfile`.
- **Stages:** one.

| Instruction | What | Why (evidence) |
|---|---|---|
| `RUN apt-get install … libgl1 libglx-mesa0 libgl1-mesa-dri libosmesa6 libglib2.0-0 libsm6 libxext6 libxrender1 libxt6 xvfb fonts-dejavu-core curl` | OpenGL/Mesa stack, X helper libs, a font, curl | Dockerfile comment: "VTK needs an OpenGL stack even off screen; OSMesa provides it headless and xvfb is the fallback when a build has no OSMesa. libGL and libglib are OpenCV's runtime needs. DejaVu is the font the map renderer labels with. curl is only here for the healthcheck below." |
| `WORKDIR /app` | working directory | `CMD` runs `app.py` from here |
| `COPY requirements.txt .` + `RUN pip install --no-cache-dir -r requirements.txt` | Flask, waitress, websockets, numpy, opencv-python-headless, matplotlib, pyvista 0.48.4, vtk 9.6.2, … (all `==` pinned) | layer caching (see above) |
| `COPY . .` | the whole build context, minus `.dockerignore` | the service is a flat set of modules plus `sources/`, `static/`, `templates/` |
| `RUN mkdir -p /data/cameras/source_mp4 /data/state` | empty mount points | comment: "Exists so the image runs with no volume mounted; compose mounts over it." |
| `ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYVISTA_OFF_SCREEN=true LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe CAMERAS_DIR=/data/cameras VIDEO_DIR=/data/cameras/source_mp4 STATE_DIR=/data/state HTTP_PORT=8080 WS_PORT=8765 LOG_LEVEL=INFO MAP_TILE_PROVIDER=osm MAP_TILE_MIN_INTERVAL=0.5 OSM_USER_AGENT=""` | headless software rendering, plus the defaults for the settings `app.py` and `mapview.py` read | `PYVISTA_OFF_SCREEN` is read by `start_xvfb_if_needed()` in `services/camera-hub/app.py`. `MAP_TILE_MIN_INTERVAL` and `OSM_USER_AGENT` are read in `services/camera-hub/mapview.py`. An empty user agent falls back to `FALLBACK_UA`, and compose sets a real one. |
| `EXPOSE 8080 8765` | documentation of the ports | comment: "8080 dashboard and REST, 8765 the websocket API other containers connect to." |
| `HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD curl -fsS http://localhost:8080/api/health \|\| exit 1` | container health | comment: "start-period covers the first scan of the descriptor folder and the sources coming up; after that a failing health check means the service is genuinely wedged rather than merely busy." Compose adds no `healthcheck:` of its own. |
| `CMD ["python", "app.py"]` | start | — |

**`.dockerignore`** (`services/camera-hub/.dockerignore`): `__pycache__/`, `*.py[cod]`, `*$py.class`, `.venv/`, `venv/`, `env/`, `.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`, `.git/`, `.gitignore`, `*.log`, `.DS_Store`, `*.md`, and, under the comment "runtime data and tests stay out of the image", `state/`, `tests/`, `.env`. The `state/`, `tests/` and `.env` rules were added in the 2026-11 reorganization (diff against `HEAD:camera_service/service/hub/.dockerignore`). Before that, the old image baked in the native run's `state/` folder (696 files). Because of `COPY . .`, everything else in the folder ends up in `/app`: `run.sh`, the `Dockerfile` itself, and the stale duplicate root modules `base.py`, `file_source.py` and `remote_source.py` next to `sources/` (see [code copies](../architecture/code-copies.md)).

**Runtime needs (from `compose.yaml`):**

- Volumes: `./infra/cameras:/data/cameras:ro` holds the descriptors and `source_mp4/`. `hub-state:/data/state` is the named volume, resolved to `camera-hub_hub-state`, and it is **persistent**: it holds `scenes.json`, the tile cache and rasters. The image runs without either, because of the `mkdir` above, but then it starts with no cameras and no saved scenes.
- Ports `8080:8080` and `8765:8765`. Compose also sets `JPEG_QUALITY`, `MAX_WIDTH`, `HTTP_THREADS=64`, `WS_PUBLIC_URL`, `OSM_USER_AGENT` and `MAP_TILE_PROVIDER`.
- Headless 3D map rendering: `app.py` sets `pv.OFF_SCREEN = True`. When there is no `DISPLAY` on Linux, it tries `pv.start_xvfb()` and ignores a failure ("OSMesa build, no xvfb needed"). If pyvista is missing, the 2D fallback still works. `LIBGL_ALWAYS_SOFTWARE`/`GALLIUM_DRIVER=llvmpipe` force Mesa's CPU rasterizer. **Unverified:** which of OSMesa or xvfb actually serves the render inside the container. The map-render checks in `services/camera-hub/tests/test_dashboard.sh` ran the hub natively, not in this image.
- Optional, commented in `compose.yaml` and `compose.dev.yaml`: `./research/detection_service/src:/app/src:ro`, the project geometry library.

**Build alone** (from the repository root): `docker build -t camera-hub:latest services/camera-hub`, or `docker compose build hub`.

---

## camera-node: `services/camera-node/Dockerfile`

- **Used by:** compose services `pi-mock-1` and `pi-mock-2`. Both have `build: ./services/camera-node` and share the image `camera-node:latest`, and they differ only in env and mounts. On a real Raspberry Pi the same image runs with a camera instead of an mp4. The header comment says: "Builds for arm64 (Raspberry Pi 4/5, 64 bit OS) and amd64 (handy for testing the node on a laptop with the file or usb backend)."
- **Base:** `python:3.11-slim-bookworm`. The reason is stated in the hub Dockerfile: the node "deliberately stays on 3.11 … because Debian's python3-picamera2 is built for the system interpreter there". *Inferred:* bookworm's system `python3` is 3.11, so packages apt installs into `/usr/lib/python3/dist-packages` match the image's `/usr/local/bin/python` 3.11 ABI.
- **Stages:** one.

| Instruction | What | Why (evidence) |
|---|---|---|
| `RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 python3-picamera2 \|\| apt-get install -y --no-install-recommends libgl1 libglib2.0-0 ; rm -rf /var/lib/apt/lists/*` | OpenCV runtime libs, plus the Pi camera stack when apt has it | comment: "python3-picamera2 is the Pi camera module stack. It exists on arm64; on amd64 apt has no such package, so the install is retried without it and the node falls back to a USB camera or an mp4. The comment is kept outside the RUN because a comment inside a line continuation is ambiguous across builders." |
| `WORKDIR /app` | — | — |
| `COPY requirements.txt .` + `RUN pip install --no-cache-dir -r requirements.txt` | `opencv-python-headless`, `numpy`, `websockets` (unpinned) | `requirements.txt` comment: the node needs only these three. Hub packages (Flask, vtk, pyvista, …) are "deliberately NOT here, so the arm64 image stays small and builds fast on a Pi". |
| `COPY pi_camera_node.py .` | the single node script | nothing else from the folder is copied: `camera.json`, `pose_mock_*.json` and the build scripts stay out of the image |
| `ENV PYTHONPATH=/usr/lib/python3/dist-packages PYTHONUNBUFFERED=1 CAMERA_ID=pi_camera HOST=0.0.0.0 PORT=8000 CAPTURE=auto FPS=15 QUALITY=80 WIDTH=1280 HEIGHT=720 MAX_WIDTH=1280 FILE=/data/mock.mp4 CONFIG_FILE=/data/camera.json` | lets the pip Python import apt's picamera2, and sets the node defaults | comments: "picamera2 comes from apt into the system python; let the venv-free image see it". "FILE and CONFIG_FILE default to /data, so mounting a video and a camera.json at those two paths is all the simulator needs — no extra -e flags. Both are optional: with no video the node falls back to a real camera, and with no camera.json it simply reports no pose." All of these variables are read by the argument parser in `services/camera-node/pi_camera_node.py` (`env("CAPTURE")`, `env("FILE")`, `env("CONFIG_FILE")`, …). |
| `EXPOSE 8000` | camera-node websocket | — |
| `CMD ["python", "pi_camera_node.py"]` | start | — |

No `HEALTHCHECK`, no `USER`.

**`.dockerignore`:** the same Python, editor and VCS rules as the hub (`__pycache__/`, `*.py[cod]`, venvs, tool caches, `.git/`, `.gitignore`, `*.log`, `.DS_Store`, `*.md`) plus `.env`, which was added in the reorganization. Because the Dockerfile copies only two files, the ignore file mostly keeps the build context small.

**Runtime needs (from `compose.yaml`):**

- `pi-mock-1`: `./infra/cameras/source_mp4/camera_2.mp4:/data/mock.mp4:ro` and `./services/camera-node/pose_mock_1.json:/data/camera.json:ro`, with `CAPTURE=file`, `CAMERA_ID=pi_mock_1`, `FPS=10`, `QUALITY=80`, `MAX_WIDTH=960`, and port `8001:8000`.
- `pi-mock-2`: `camera_3.mp4` and `pose_mock_2.json`, with `CAMERA_ID=pi_mock_2`, `FPS=8`, `QUALITY=75`, `MAX_WIDTH=960`, and port `8002:8000`.
- The compose comment on the pose mount says: "Edit this file while running and the hub picks up the new aim."
- With `CAPTURE=auto` (the image default), the backends are tried in the order `picamera2`, `usb`, `file` (`pi_camera_node.py`, line ~197).
- On a Pi, the Dockerfile's own usage comment says the CSI ribbon camera needs the host's libcamera devices: `docker run --rm -p 8000:8000 --device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro camera-node`. A USB camera needs only `--device /dev/video0`. *Unverified:* neither command was run on real hardware.

**Build alone:** `docker build -t camera-node services/camera-node`, which is the usage comment inside the Dockerfile. `bash services/camera-node/build_pi.sh` does the same for the current machine's architecture. Through compose: `docker compose build pi-mock-1`. The arm64 build is described in [Multi-arch build for the Raspberry Pi](#multi-arch-build-for-the-raspberry-pi).

**Limitations (inferred from the Dockerfile, not exercised):**

- The `RUN` ends with `; rm -rf …`, so its exit status is the status of `rm`. If **both** apt installs fail (for example, no network), the build still succeeds, and the image has no `libgl1`/`libglib2.0-0` and no picamera2.
- The base image's apt sources are Debian's, and no Raspberry Pi repository is added. The claim that `python3-picamera2` installs on arm64 rests on the Dockerfile comment. **Unverified** in this session: no arm64 build was run.
- `PYTHONPATH=/usr/lib/python3/dist-packages` is searched **before** pip's site-packages. On arm64, any apt package pulled in with picamera2 (for example a Debian numpy) could shadow the pip version. *Inferred.* No conflict was observed or tested.

---

## hub-consumer: `services/hub-consumer/Dockerfile`

- **Used by:** compose service `consumer` (profile `demo`, container `camera-consumer`, image `hub-consumer:latest`), with `build: ./services/hub-consumer`.
- **Base:** `python:3.12-slim-bookworm`. Comment: "Python 3.12 to match the pinned websockets version this was tested with."
- **Stages:** one.

| Instruction | What | Why (evidence) |
|---|---|---|
| `WORKDIR /app` | — | — |
| `COPY requirements.txt .` + `RUN pip install --no-cache-dir -r requirements.txt` | `websockets==17.0.1` | `services/hub-consumer/requirements.txt` is **new in the reorganization**. The Dockerfile always copied it, but it did not exist, so this image could not be built before 2026-11-01. |
| `COPY consumer.py .` | the single script | — |
| `ENV PYTHONUNBUFFERED=1 HUB_URL=ws://hub:8765` | default hub address (the compose service name) | `consumer.py` reads `HUB_URL` as the default of `--url` |
| `CMD ["python", "consumer.py", "--all"]` | subscribe to every camera | comment: "Subscribes to every camera, present and future. Override the command to pick specific ones or to write frames out" |

No `EXPOSE` (the consumer is only a client), no `HEALTHCHECK`, no `USER`.

**`.dockerignore`:** the usual Python and VCS rules plus `*.md`, `.env` and `captured/`. The last two were added in the reorganization, so frames saved into the bind-mounted folder are not sent as build context.

**Runtime needs (from `compose.yaml`):** `./services/hub-consumer/captured:/captured`, which is git-ignored. Compose overrides the command with `["python", "consumer.py", "--all", "--save-dir", "/captured", "--print-every", "50"]` and sets `HUB_URL: ws://hub:8765`. The container runs as root, so saved frames are root-owned on the host (*inferred*).

**Build alone:** `docker build -t hub-consumer:latest services/hub-consumer`, or `docker compose --profile demo build consumer`.

---

## dashboard: `services/dashboard/Dockerfile`

- **Used by:** compose service `dashboard` (container `custo-web`, image `custo-web:latest`), with `build: ./services/dashboard`.
- **Location change:** this file used to be `dashboard_service/service/build/Dockerfile`. That `build/` context held no application source and no `requirements.txt`, so the old compose file could not build it. It now sits at the service root, and its content is unchanged (diff against `HEAD`).
- **Base:** `python:3.11-slim`. This tag is not pinned to a Debian release, and it resolved to trixie in the 2026-11-01 build. No comment explains the choice of 3.11.
- **Stages:** one.

| Instruction | What | Why (evidence) |
|---|---|---|
| `WORKDIR /app` | — | — |
| `COPY requirements.txt .` + `RUN pip install --no-cache-dir -r requirements.txt` | Flask, Flask-SocketIO, simple-websocket, websockets, pydeck, numpy (`>=`/`<` ranges) | comment: "Install dependencies first for better layer caching." The reasons for each package are in the comments of `services/dashboard/requirements.txt`. For example, `simple-websocket` "enables the WebSocket transport in threading mode". |
| `COPY . .` | all the application code | comment: "App code." |
| `ENV DASHBOARD_HOST=0.0.0.0 DASHBOARD_PORT=5000` | listen on all interfaces inside the container | read by `services/dashboard/config.py` |
| `EXPOSE 5000` | — | — |
| `CMD ["python", "app.py"]` | start | compose repeats this as `command: ["python", "app.py"]` |

No `HEALTHCHECK`, no `USER`. Only this image does not set `PYTHONUNBUFFERED`.

**`.dockerignore`:** the usual Python and VCS rules, plus, under "local data and secrets stay out of the image", `video_source/`, `videos/` and `.env`. Those three were added in the reorganization. The file has no `*.md` rule, so `README.md` is copied, and so are `test/`, `default_load/`, `static/` and `templates/`.

**Runtime needs (from `compose.yaml`):**

- `./services/dashboard/videos:/app/videos:ro`, with `VIDEO_FOLDER=/app/videos`. The image itself contains no clips, because `videos/` and `video_source/` are ignored. The code default `VIDEO_FOLDER=video_source` in `config.py` would point at `/app/video_source`, which does not exist in the image.
- Compose also sets `SECRET_KEY=${DASHBOARD_SECRET_KEY:-change-me}`, `HUB_WS_URL` and `HUB_HTTP_URL` (defaults `ws://hub:8765` and `http://hub:8080`), and `extra_hosts: host.docker.internal:host-gateway`, and publishes port `5000:5000`.
- Development: `compose.dev.yaml` bind-mounts `./services/dashboard:/app` over the baked copy. `.dockerignore` does not apply to that mount. The file also sets `PYTHONDONTWRITEBYTECODE=1`, with the comment "no root-owned __pycache__ in the mounted source tree". There is no reloader, so edits need a restart. See [Docker development](docker-development.md).

**Build alone:** `docker build -t custo-web:latest services/dashboard`, or `docker compose build dashboard`.

---

## detector: `services/detector/Dockerfile` (stages `runtime`, `demo`, final unnamed)

- **Used by:**
  - target `runtime`: compose services `detector` (with `args: TORCH: ${TORCH:-none}`) and `detector-demo` (no `args`, so the Dockerfile default `none` applies). Both are tagged `detector:latest`.
  - target `demo`: compose services `mock-hub` and `mock-dashboard`, both tagged `detector-demo:latest` (profile `detector-demo`).
  - All four have the build context `./services/detector`.
- **Base:** `python:3.12-slim`. This tag resolved to trixie in the 2026-11-01 build.
- **Header comment** (usage, run from inside `services/detector/`):
  `docker build -t detector .` gives "NumPy only (the default)". `--build-arg TORCH=cpu` adds "PyTorch, CPU wheels". `--build-arg TORCH=cuda` adds "PyTorch with CUDA (run with --gpus all)". `docker build -t detector-demo --target demo .` adds the "simulated hub and stand-in dashboard". The comment also says: "The image listens on nothing: the service only makes outgoing connections, to the hub and to the dashboard named in config.yaml."

### Stage `runtime`

| Instruction | What | Why (evidence) |
|---|---|---|
| `FROM python:3.12-slim AS runtime` | the service image | — |
| `ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1` | logs, no `.pyc`, no pip cache | — |
| `WORKDIR /app` | — | the `--config /app/config.yaml` path and the relative `dump_dir: debug` resolve here |
| `COPY requirements.txt .` + `RUN pip install -r requirements.txt` | numpy, pillow, pyyaml, websockets, `python-socketio[asyncio_client]` | `requirements.txt` comment: "The service. Nothing else is needed to run it on NumPy." |
| `ARG TORCH=none` + `RUN case "$TORCH" in none) ;; cpu) pip install torch --index-url https://download.pytorch.org/whl/cpu ;; cuda) pip install torch ;; *) echo "TORCH must be none, cpu or cuda" >&2; exit 1 ;; esac` | optional PyTorch | Only `backend: torch` needs it (`services/detector/requirements-torch.txt`). Any other value fails the build. The `ARG` comes after the base dependencies, so switching `TORCH` does not reinstall them. |
| `COPY detector/ detector/` + `COPY config.yaml .` | the package and a default config | compose bind-mounts `config.yaml` over the baked copy |
| `RUN useradd --create-home --uid 10001 detector && mkdir -p /app/debug && chown detector /app/debug` | unprivileged user, writable snapshot folder | comment: "not root; /app/debug is where snapshots go when debug.enabled is true" |
| `USER detector` | run as uid 10001 | — |
| `ENTRYPOINT ["python", "-m", "detector"]` + `CMD ["--config", "/app/config.yaml"]` | start | compose overrides the `ENTRYPOINT` only for the stand-ins |

### Stage `demo`

`FROM runtime AS demo` + `COPY tools/ tools/`. This is the runtime image plus `services/detector/tools/`: `mock_hub/` (a simulated hub) and `mock_dashboard.py` (a stand-in dashboard), among other tools. It installs nothing extra. The stand-ins use websockets, python-socketio and aiohttp, which come with the runtime requirements. The 2026-11-01 smoke test confirms they run: `detector-demo` connected to `ws://mock-hub:8765`, and its dashboard output became ready. It inherits `USER detector` and the detector `ENTRYPOINT`, so compose sets `entrypoint: ["python", "tools/mock_hub/run.py"]` / `["python", "tools/mock_dashboard.py"]` and `command: ["--host", "0.0.0.0", …]`.

### Final unnamed stage

`FROM runtime`, with no further instructions. Its comment says: "`docker build .` with no --target gives the plain service". Without it, a target-less build would produce the **last** stage, `demo`. The result is the same as `--target runtime`, which is what compose asks for explicitly.

**`.dockerignore`:** `**/__pycache__`, `.pytest_cache`, `debug`, `docs`, `tests`, `viewer`, `*.npz`, `*.jsonl`, `.git`, and `.env` (the last added in the reorganization). The Dockerfile copies only `requirements.txt`, `detector/`, `config.yaml` and, for `demo`, `tools/`. The ignore list therefore mainly keeps the context small and keeps bytecode and snapshots out of the copied folders.

**Runtime needs (from `compose.yaml`):**

- `./services/detector/config.yaml:/app/config.yaml:ro`. The compose comment says the file is read once at start: after editing it, run `docker compose up -d --force-recreate detector`.
- `./services/detector/debug:/app/debug`, used when `debug.enabled: true`. The committed `config.yaml` has it set to `true`. **uid 10001 and folder ownership:** the bind mount hides the image's `chown`-ed `/app/debug`, so the **host** folder must be writable by uid 10001. Today `services/detector/debug` is owned by uid 10001 (group root, mode 755), as observed with `ls -ld`. The folder is tracked in git (`services/detector/debug/latest.npz`), so a fresh clone creates it owned by the cloning user, and uid 10001 cannot write to it unless the mode allows (*inferred*). The debug output then fails its write probe. It logs the fix, `sudo chown 10001 ./debug` (`DebugSink._explain` in `services/detector/detector/outputs/debug_dump.py`), and retries with backoff. Detection keeps running (`services/detector/detector/outputs/base.py`, `_run`). The `isolated` overlay replaces this mount with a tmpfs.
- Compose sets `HUB_URL` and `DASHBOARD_URL` (defaults `ws://hub:8765` and `http://dashboard:5000`) and `extra_hosts: host.docker.internal:host-gateway`. The service publishes no ports.
- GPU: needs `TORCH=cuda`, `backend: torch` in `config.yaml`, and the `deploy.resources.reservations.devices` block that is commented out in `compose.yaml`. **Unverified:** no torch or GPU build was run.

**Build alone** (from the repository root):

```bash
docker build -t detector:latest --target runtime services/detector                      # NumPy only
docker build -t detector:latest --target runtime --build-arg TORCH=cpu services/detector  # + CPU torch
docker build -t detector-demo:latest --target demo services/detector                    # + mock hub / dashboard
TORCH=cpu docker compose build detector                                                 # same via compose
```

`TORCH=cpu docker compose config` resolves the detector's `args` to `TORCH: cpu` (checked 2026-11-01).

**Limitation (verified from the resolved config):** `detector` and `detector-demo` share the tag `detector:latest`, but only `detector` passes `TORCH`. Building `detector-demo` (for example `docker compose --profile detector-demo up --build detector-demo`) rebuilds `detector:latest` with `TORCH=none`. That replaces a torch-enabled image built earlier.

---

## skysim: `services/skysim/Dockerfile`

- **Used by:** compose service `skysim` (profile `sim`, container `skysim`, image `skysim:latest`), with `build: ./services/skysim`.
- **Base:** `ubuntu:24.04`, not a `python:` image. The header comment: "skysim: simulated sky cameras (pi_camera_node protocol) + web viewer". No comment explains the choice of Ubuntu.
- **Stages:** one.

| Instruction | What | Why (evidence) |
|---|---|---|
| `ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 VTK_DEFAULT_OPENGL_WINDOW=vtkEGLRenderWindow` | non-interactive apt, quiet pip, VTK through EGL | `skysim/__main__.py` sets the same VTK default with `os.environ.setdefault` and the comment "headless OpenGL through EGL (Mesa llvmpipe in the container, or a GPU driver)". Because `DEBIAN_FRONTEND` is set with `ENV`, not `ARG`, it stays in the runtime environment (seen in `docker image inspect`). It does no harm. |
| `RUN apt-get install … python3 python3-venv libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libglx-mesa0 libgles2 libgbm1 libopengl0 libglib2.0-0 fonts-dejavu-core ca-certificates` | Python, a Mesa EGL/GL stack, a font | comment: "Python + headless OpenGL through EGL (Mesa llvmpipe renders on the CPU, no display and no GPU needed) + a font for the sky / ground labels." No comment says why `ca-certificates` is there. |
| `RUN python3 -m venv /opt/venv` + `ENV PATH=/opt/venv/bin:$PATH` | a venv that `python`/`pip` resolve to | *Inferred* (no comment): Ubuntu 24.04's system Python refuses a global `pip install` (PEP 668, "externally managed"). |
| `WORKDIR /app` | — | — |
| `COPY requirements.txt .` + `RUN pip install -r requirements.txt` | pyvista 0.49.0, vtk 9.7.0, numpy, scipy, opencv-python-headless, pillow, pyyaml, websockets, aiohttp | — |
| `COPY skysim/ /app/skysim/`, `COPY tools/ /app/tools/`, `COPY config/ /app/config/`, `COPY scenes/ /app/scenes/` | code, tools, default config and scene | the image runs without mounts |
| `RUN mkdir -p /app/output` | videos of the recorded scenarios, truth log, probe output | — |
| `EXPOSE 6000-6003 8090` | camera websockets and viewer | comment: "6000-6003: one websocket per camera (ports come from the scene urls)", "8090: web viewer" |
| `HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/state', timeout=4)"` | viewer health, without curl | `--retries` is not set, so Docker's default applies. No comment explains the 90 s start period. |
| `CMD ["python", "-m", "skysim", "--config", "/app/config/sim_config.yaml"]` | start | `sim_config.yaml` names `scene: ../scenes/scene-1.json`, which is resolved relative to the config file (`locate` in `services/skysim/skysim/config.py`). The scenario and the mode come from `SKYSIM_SCENARIO` and `SKYSIM_MODE` |

No `USER`: it runs as root.

**`.dockerignore`:** `output/`, `**/__pycache__/`, `*.pyc`, `.git/`, and `.env` (added in the reorganization). The Dockerfile copies only named folders, so `README.md` is not in the image either.

**Runtime needs (from `compose.yaml`):**

- `./services/skysim/config:/app/config`: `sim_config.yaml` and `scenarios/`. In live mode `image` and `objects` apply when the file is saved, everything else needs a restart (`watch_config` in `__main__.py`).
- `./services/skysim/scenes:/app/scenes` and `./services/skysim/output:/app/output`. The output folder is git-ignored and root-owned on the host; it receives the [videos of the recorded scenarios](../running/simulation-scenarios.md#the-videos). The isolated overlay mounts config and scenes read-only and the output as tmpfs.
- Ports `6000-6003` and `8090`, and `LOG_LEVEL=INFO`. `LP_NUM_THREADS` ("CPU threads Mesa uses to render") is set to `${LP_NUM_THREADS:-4}` in `compose.yaml`.
- Rendering is CPU-only through Mesa llvmpipe over EGL. No display and no GPU device are needed (Dockerfile comment).

**Build alone:** `docker build -t skysim:latest services/skysim`, or `docker compose --profile sim build skysim`.

---

## Building the images

### Through Compose (the normal way)

Compose takes context, target and args from `compose.yaml`, so these commands give the same images as the plain `docker build` lines in each section. All of them were checked against `docker compose build --help` (Compose v5.5.1).

```bash
docker compose build                                   # default profile: hub, pi-mock-1, pi-mock-2, dashboard, detector
docker compose build hub                               # one service
docker compose --profile sim build skysim
docker compose --profile demo build consumer
docker compose --profile detector-demo build mock-hub mock-dashboard detector-demo
docker compose build --no-cache --pull dashboard       # ignore the layer cache, re-pull the base image
docker compose up --build                              # build what is needed, then start (see docker-commands.md)
```

A throw-away build that does not retag the images a running deployment uses gets the `custodes-isolated/*` tags from the isolated overlay:

```bash
docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated \
    --profile sim --profile demo --profile detector-demo build
```

More commands for running the stack: [Docker commands](docker-commands.md) and [startup scenarios](startup-scenarios.md).

### Plain `docker build` (from the repository root)

| Image | Command |
|---|---|
| hub | `docker build -t camera-hub:latest services/camera-hub` |
| camera node | `docker build -t camera-node services/camera-node` |
| example consumer | `docker build -t hub-consumer:latest services/hub-consumer` |
| dashboard | `docker build -t custo-web:latest services/dashboard` |
| detector | `docker build -t detector:latest --target runtime services/detector` (add `--build-arg TORCH=cpu` or `TORCH=cuda`) |
| detector demo stand-ins | `docker build -t detector-demo:latest --target demo services/detector` |
| skysim | `docker build -t skysim:latest services/skysim` |

These lines are derived from `compose.yaml` (same context, Dockerfile, target and args). The compose-driven builds were verified on 2026-11-01. These exact `docker build` invocations were not run.

**Tag caution:** the tags above are the ones `compose.yaml` uses. Building with them replaces what the next `docker compose up` (without `--build`) recreates containers from. Containers that are already running keep their image until they are recreated. To try a build without affecting the deployment, use a different tag, for example `docker build -t camera-hub:try services/camera-hub`.

### Multi-arch build for the Raspberry Pi

`services/camera-node/build_for_pi.sh` cross-builds the node for a 64-bit Pi and ships it over ssh:

```bash
bash services/camera-node/build_for_pi.sh
# = docker buildx build --platform linux/arm64 -t camera-node:arm64 --load services/camera-node
#   docker save camera-node:arm64 | gzip | ssh <user@pi> 'gunzip | docker load'
```

- The script uses `"$(dirname "$0")"` as context, so it works from any directory. It is not executable (git mode `100644`), so call it with `bash`.
- The ssh destination is **hard-coded** in the script. Check or edit it for your Pi before running.
- It needs a buildx builder that can produce `linux/arm64`. On this development machine (2026-11-01), `docker buildx ls` lists only `linux/amd64 (+3), linux/386` for the default builder, so arm64 emulation (QEMU/binfmt) is not registered. The script would most likely fail here as it stands (*inferred*, not run). Registering emulation is a privileged, host-wide change and needs the owner's approval.
- The alternative is to build natively on the Pi: copy `services/camera-node/` to the Pi and run `bash build_pi.sh` there, which runs `docker build -t camera-node "$(dirname "$0")"` for the machine's own architecture.
- On the Pi the image is tagged `camera-node:arm64`, so use that tag in the `docker run` lines from the Dockerfile comment (see the camera-node section).
- **Unverified:** no arm64 build and no deployment to a real Pi were done during the reorganization.

---

## Image-equivalence verification (2026-11-01)

The reorganization moved the build contexts. To check that it did not change the images, every image was rebuilt under `custodes-isolated/*` (54 s, with cache) and compared with the images the owner already had:

| Old image | New build | Entrypoint, Cmd, WorkingDir, User, ExposedPorts, Healthcheck | Env | `/app` file list |
|---|---|---|---|---|
| `camera-hub-hub:latest` (2026-08-23) | `custodes-isolated/camera-hub` | identical | identical except `PYTHON_VERSION`/`PYTHON_SHA256` | identical **minus the 696 `state/` files** the old image had baked in (the new `.dockerignore` excludes `state/` and `tests/`) |
| `camera-node:latest` (2026-08-30) | `custodes-isolated/camera-node` | identical | same exception | identical |
| `custo-web:latest` (2026-07-05) | `custodes-isolated/custo-web` | identical | same exception | differs: the old image predates the current dashboard code |
| `detector:latest` (2026-10-07) | `custodes-isolated/detector` | identical | same exception | identical |
| `skysim:latest` (2026-10-05) | `custodes-isolated/skysim` | identical | same exception | identical |
| (none: could not be built before) | `custodes-isolated/hub-consumer` | — | — | — |

- The `PYTHON_VERSION`/`PYTHON_SHA256` differences come from the floating base tags (base-image patch releases), not from the move.
- The `/app` file contents are byte-identical to the moved service folders.
- The six config fields were re-checked with `docker image inspect` while this note was written, and they still match for all five pairs.
- Sizes of the new builds: camera-hub 1.41 GB, skysim 1.48 GB, camera-node 591 MB, custo-web 264 MB, detector 230 MB, detector-demo 230 MB, hub-consumer 133 MB.
- **What changed in the files** (diff against `HEAD`): the Dockerfiles are unchanged, except the dashboard's location and one usage comment in `services/camera-node/Dockerfile` (it was `./pi`, now `services/camera-node`). Every `.dockerignore` gained `.env`. The hub's also gained `state/` and `tests/`, the consumer's `captured/`, and the dashboard's `video_source/` and `videos/`.
- The isolated stack built from these images passed `tests/smoke/compose-smoke.sh` (27/27). See [testing](testing.md).

## Known limitations (summary)

- The hub image runs as root and copies its stale duplicate root modules (`base.py`, `file_source.py`, `remote_source.py`). Its first comment still says `pi/Dockerfile`.
- The camera-node apt `RUN` cannot fail once `rm` runs (see the camera-node section). Its picamera2 install on arm64 is unverified.
- `detector:latest` is shared by `detector` and `detector-demo`, and only one of them passes `TORCH`.
- The host folder `services/detector/debug` must be writable by uid 10001.
- No base image is digest-pinned. The dashboard, detector and skysim dependencies are ranges, so rebuilds are not reproducible byte for byte.
- Only `hub` and `skysim` have a health check. Compose `depends_on` uses `service_started`, so readiness relies on the applications' reconnect loops. See [Docker Compose architecture](docker-compose-architecture.md).

## Unverified / needs verification

- Which OpenGL path (OSMesa or xvfb) the hub image uses for 3D map renders.
- `python3-picamera2` availability and behaviour in the arm64 image. `build_for_pi.sh` was not run.
- `TORCH=cpu` and `TORCH=cuda` builds, and GPU runtime.
- The `docker run` device flags for a CSI or USB camera on a real Pi.

## Related notes

- [Docker Compose architecture](docker-compose-architecture.md): services, profiles, network, volumes
- [Docker commands](docker-commands.md) · [Docker development](docker-development.md) · [Startup scenarios](startup-scenarios.md)
- [Docker runtime (pre-reorganization inventory)](docker-runtime.md) · [Testing](testing.md)
- [Reorganization report](../architecture/reorganization-report.md) · [ADR 0001: single root Compose project](../decisions/0001-single-root-compose-project.md)
- Services: [camera-hub](../services/camera-hub.md) · [camera-node](../services/camera-node.md) · [hub-consumer-example](../services/hub-consumer-example.md) · [dashboard](../services/dashboard.md) · [detector](../services/detector.md) · [skysim](../services/skysim.md)
