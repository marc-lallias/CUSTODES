---
type: operations
status: current
confidence: verified
date: 2026-11-01
evidence:
  - compose.yaml
  - compose.dev.yaml
  - infra/compose.isolated.yaml
  - .env.example
  - services/*/Dockerfile
---
# Docker Compose architecture

Since the 2026-11-01 reorganization the whole application is **one Compose project**, `custodes`, defined
by `compose.yaml` at the repository root. Two optional overlays change it for development
(`compose.dev.yaml`) and for a throw-away copy next to a live deployment (`infra/compose.isolated.yaml`).

This note explains how the project is put together. Related notes:
[Docker commands](docker-commands.md) (copy-paste commands), [Startup scenarios](startup-scenarios.md),
[Dockerfiles](dockerfiles.md), [Docker development](docker-development.md),
[Startup dependencies](../architecture/startup-dependencies.md) and the decision record
[0001 single root Compose project](../decisions/0001-single-root-compose-project.md).

Where the facts come from: the three Compose files and `.env.example`, read directly; values resolved with
`docker compose config` (read only, 2026-11-01); health checks read with `docker image inspect` on the
`custodes-isolated/*` images; behaviour checked by `tests/smoke/compose-smoke.sh` (27/27 passed in an
isolated project). Anything not checked that way is marked *inferred* or *Unknown / needs verification*.

---

## 1. Summary

- One project (`name: custodes`), one network (`custodes_default`). Containers call each other by
  **service name**: `ws://hub:8765`, `http://dashboard:5000`, `ws://pi-mock-1:8000`, `ws://skysim:6000`.
- With no profile, five services start: `hub`, `pi-mock-1`, `pi-mock-2`, `dashboard`, `detector`. The
  profiles `demo`, `sim` and `detector-demo` add services on top of those five.
- There is one named volume, `hub-state`. Its real Docker name is **`camera-hub_hub-state`**, the volume
  the old `camera-hub` project created, so the hub keeps its scenes and tile cache.
- Every `depends_on` uses `service_started`. Only `hub` and `skysim` have health checks, and both come from
  their images. Readiness is handled by the applications, which reconnect by themselves. The one exception
  is the example `consumer`, which depends on its restart policy (see
  [section 9](#9-depends_on-health-checks-and-readiness)).
- Every value written as `${VAR:-default}` can be overridden from a `.env` file next to `compose.yaml` or
  from the shell. All 16 variables are listed in `.env.example`.

---

## 2. The three Compose files

| File | Role | How it is used | Verified |
|---|---|---|---|
| `compose.yaml` | The application: 10 services, the `hub-state` volume, project name `custodes` | `docker compose ...` from the repo root (found automatically) | `docker compose config -q` OK with no profile, with each of `demo`, `sim`, `detector-demo`, and with `'*'` |
| `compose.dev.yaml` | Development overlay. Contains only what differs: the dashboard source is mounted live, and the hub and skysim log at `LOG_LEVEL: DEBUG` | `docker compose -f compose.yaml -f compose.dev.yaml up --build` | config OK; dashboard source mount live and `GET /` 200 in an isolated run |
| `infra/compose.isolated.yaml` | Throw-away copy that runs **next to** a live stack: no fixed container names, no published ports, `custodes-isolated/*` image tags, tmpfs instead of persistent or writable mounts | `docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated ...` | config OK; used by `tests/smoke/compose-smoke.sh` (27/27) |

An overlay's relative paths resolve against the **project directory**, which is the folder of the first
`-f` file (the repo root). So `./services/...` inside `infra/compose.isolated.yaml` still means
`<repo>/services/...`. This was checked with `docker compose config`, which prints absolute paths under
`/home/ml/Git/CUSTODES/`.

---

## 3. Services and what they do

| Service | Responsibility | Build (context / target) | Image | `container_name` | Restart | Profile | Service note |
|---|---|---|---|---|---|---|---|
| `hub` | Camera hub: scenes, cameras, timestamped frames. Console and REST on 8080, websocket API on 8765 | `./services/camera-hub` | `camera-hub:latest` | `camera-hub` | `unless-stopped` | none (always) | [camera-hub](../services/camera-hub.md) |
| `pi-mock-1` | Stand-in Raspberry Pi camera node playing `camera_2.mp4` (`CAPTURE: file`, 10 fps) | `./services/camera-node` | `camera-node:latest` | `pi-mock-1` | `unless-stopped` | none | [camera-node](../services/camera-node.md) |
| `pi-mock-2` | Second stand-in node playing `camera_3.mp4` (8 fps, quality 75) | `./services/camera-node` | `camera-node:latest` | `pi-mock-2` | `unless-stopped` | none | [camera-node](../services/camera-node.md) |
| `dashboard` | deck.gl map dashboard. Imports scenes and poses from the hub, proxies the hub's MJPEG and snapshots, receives the detector's voxels over Socket.IO | `./services/dashboard` | `custo-web:latest` | `custo-web` | `unless-stopped` | none | [dashboard](../services/dashboard.md) |
| `detector` | Takes frames from the hub and sends voxels to the dashboard. Listens on nothing | `./services/detector`, target `runtime`, build arg `TORCH=${TORCH:-none}` | `detector:latest` | none (generated) | `unless-stopped` | none | [detector](../services/detector.md) |
| `consumer` | Example downstream client. Subscribes to every camera and writes frames to `/captured` | `./services/hub-consumer` | `hub-consumer:latest` | `camera-consumer` | `unless-stopped` | `demo` | [hub-consumer-example](../services/hub-consumer-example.md) |
| `skysim` | Simulated sky cameras (one camera websocket per scene camera) and a ground-truth web viewer | `./services/skysim` | `skysim:latest` | `skysim` | `unless-stopped` | `sim` | [skysim](../services/skysim.md) |
| `mock-hub` | Simulated hub from `services/detector/tools/mock_hub/run.py` (`--host 0.0.0.0`) | `./services/detector`, target `demo` | `detector-demo:latest` | none | none | `detector-demo` | [detector](../services/detector.md) |
| `mock-dashboard` | Stand-in dashboard from `services/detector/tools/mock_dashboard.py` (`--host 0.0.0.0 --demo-scene`) | `./services/detector`, target `demo` | `detector-demo:latest` | none | none | `detector-demo` | [detector](../services/detector.md) |
| `detector-demo` | The real detector image pointed at the two stand-ins | `./services/detector`, target `runtime` (no build args) | `detector:latest` | none | none | `detector-demo` | [detector](../services/detector.md) |

Notes:

- The container names `camera-hub`, `pi-mock-1`, `pi-mock-2`, `custo-web`, `camera-consumer` and `skysim`
  were kept from the old projects on purpose. If an old container with the same name is still running,
  Compose stops with a name conflict instead of starting a second copy next to it. Services without a
  `container_name` get Compose's generated name, `<project>-<service>-<index>`, for example
  `custodes-detector-1` (Compose's naming scheme, *inferred*: this project was not started on the host).
- The `hub` command is the image default `python app.py`. `dashboard` sets `command: ["python", "app.py"]`.
  `detector` and `detector-demo` use the image `ENTRYPOINT ["python", "-m", "detector"]` with
  `CMD ["--config", "/app/config.yaml"]`. `consumer` overrides the command with
  `consumer.py --all --save-dir /captured --print-every 50` (source: each service's `Dockerfile`).
- The hub only connects to a camera node when a scene contains a **remote** camera with that node's URL,
  for example `ws://pi-mock-1:8000`. The committed descriptor `infra/cameras/cameras.json` defines two
  `file` cameras (`zenith`, `north_east`) and no remote ones. The smoke test adds remote cameras over
  `POST /api/scenes/{scene}/cameras` (`tests/smoke/compose-smoke.sh`). Whether the scenes stored in
  the real `hub-state` volume reference the mock nodes is *Unknown*: the volume's contents were not read.

---

## 4. Profiles

A service with `profiles:` starts only when its profile is enabled. Services without a profile always
start. Enabling a profile **adds** its services to the default five. It does not replace them.
This was checked with `docker compose --profile <p> config --services`.

| Command | Services started |
|---|---|
| `docker compose up -d` | `hub`, `pi-mock-1`, `pi-mock-2`, `dashboard`, `detector` |
| `docker compose --profile demo up -d` | the five + `consumer` |
| `docker compose --profile sim up -d` | the five + `skysim` |
| `docker compose --profile detector-demo up -d` | the five + `mock-hub`, `mock-dashboard`, `detector-demo` |
| `docker compose --profile detector-demo up --build detector-demo` | only `detector-demo` and its `depends_on` (`mock-hub`, `mock-dashboard`). This is the form recommended in `compose.yaml` |
| `docker compose --profile '*' ...` | all 10 services (`'*'` was checked with `config`) |

Profiles can be combined: `--profile sim --profile demo`. Naming services after `up` starts only those
services and their `depends_on`. `--no-deps` starts the named service alone.

```mermaid
flowchart TB
  subgraph P0["No profile: always started"]
    hub0["hub"]
    pm1["pi-mock-1"]
    pm2["pi-mock-2"]
    dsh["dashboard"]
    det["detector"]
  end
  subgraph PD["--profile demo"]
    con["consumer"]
  end
  subgraph PS["--profile sim"]
    sky["skysim"]
  end
  subgraph PDD["--profile detector-demo"]
    mh["mock-hub"]
    md["mock-dashboard"]
    dd["detector-demo"]
  end
  dsh -->|"depends_on (service_started)"| hub0
  det -->|"depends_on (service_started)"| hub0
  con -->|depends_on| hub0
  dd -->|depends_on| mh
  dd -->|depends_on| md
```

What the `detector-demo` profile is for: it runs the detector against a simulated hub and a stand-in
dashboard, so the detector can be tried without cameras. Open `http://localhost:5001` (or
`MOCK_DASHBOARD_PORT`). Port 5000 belongs to the real dashboard.

---

## 5. Network and service-name DNS

`compose.yaml` declares no networks, so every service joins the project's default network, which resolves to
`custodes_default` (`docker compose config` → `networks.default.name: custodes_default`). No service uses
`network_mode: host` any more.

- **Service names** resolve through Docker's embedded DNS on that network: `hub`, `pi-mock-1`, `dashboard`,
  `skysim`, `mock-hub` and so on. This is verified by the smoke test: the hub container reached
  `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000` and `ws://skysim:6000`, the detector logged
  `connected to hub ws://hub:8765`, and the dashboard connected to `ws://hub:8765`.
- **Container names** (`camera-hub`, `custo-web`, ...) normally resolve too on a user-defined network
  (*inferred* from Docker's behaviour, not exercised: the isolated test project has no container names).
  The applications and the defaults use **service names only**. Use those.
- **`localhost` / `127.0.0.1` inside a container is the container itself**, never a peer. `.env.example`
  warns about this.
- **`host.docker.internal`** is mapped to the host gateway (`extra_hosts: host.docker.internal:host-gateway`)
  on `dashboard` and `detector` only. It is there for peers that run natively on the Docker host (see
  [section 10](#10-external-dependencies)). `hub` has no such entry.

```mermaid
flowchart LR
  user["Browser on the host or LAN"]
  subgraph NET["Docker network custodes_default"]
    hub["hub (camera-hub)<br/>8080 HTTP + REST<br/>8765 websocket API"]
    pi1["pi-mock-1<br/>8000 ws"]
    pi2["pi-mock-2<br/>8000 ws"]
    dash["dashboard (custo-web)<br/>5000 HTTP + Socket.IO"]
    det["detector<br/>no listening port"]
    con["consumer (camera-consumer)<br/>profile demo"]
    sky["skysim<br/>6000-6003 ws, 8090 viewer<br/>profile sim"]
  end
  osm["Map tile servers<br/>(OSM or MAP_TILE_PROVIDER)"]
  cdn["Browser CDNs<br/>unpkg, cdn.socket.io, fonts, CARTO"]
  pis["Physical Pi nodes<br/>ws://LAN-address:8000"]

  hub -->|"ws://pi-mock-1:8000"| pi1
  hub -->|"ws://pi-mock-2:8000"| pi2
  hub -->|"ws://skysim:6000..6003"| sky
  hub -.->|"remote camera URL"| pis
  hub -->|"HTTPS tiles"| osm
  dash -->|"HUB_WS_URL ws://hub:8765<br/>HUB_HTTP_URL http://hub:8080"| hub
  det -->|"HUB_URL ws://hub:8765"| hub
  det -->|"DASHBOARD_URL http://dashboard:5000<br/>Socket.IO"| dash
  con -->|"HUB_URL ws://hub:8765"| hub
  user -->|"localhost:8080, :8765"| hub
  user -->|"localhost:5000"| dash
  user -->|"localhost:8090"| sky
  user -.-> cdn
```

The `detector-demo` profile uses the same network: `detector-demo` → `ws://mock-hub:8765` and
`http://mock-dashboard:5000`. Both values are fixed in `compose.yaml` and are not interpolated.

Who connects to whom, and where each address is set:

| Client (container) | Target | Address | Set by |
|---|---|---|---|
| `dashboard` | hub websocket | `ws://hub:8765` | `HUB_WS_URL=${HUB_WS_URL:-ws://hub:8765}` |
| `dashboard` | hub REST / MJPEG / snapshot proxy | `http://hub:8080` | `HUB_HTTP_URL=${HUB_HTTP_URL:-http://hub:8080}` |
| `detector` | hub websocket | `ws://hub:8765` | `HUB_URL=${HUB_URL:-ws://hub:8765}`. It wins over `${HUB_URL:-ws://localhost:8765}` in `services/detector/config.yaml` |
| `detector` | dashboard Socket.IO | `http://dashboard:5000` | `DASHBOARD_URL=${DASHBOARD_URL:-http://dashboard:5000}` |
| `consumer` | hub websocket | `ws://hub:8765` | fixed `HUB_URL: ws://hub:8765` (also the image `ENV`) |
| `detector-demo` | stand-ins | `ws://mock-hub:8765`, `http://mock-dashboard:5000` | fixed in `compose.yaml` |
| `hub` | camera nodes / skysim | URL of each remote camera in a scene | scene data (console or REST), not Compose |
| browser | hub websocket | same host name as the console page, port 8765 | `WS_PUBLIC_URL=${WS_PUBLIC_URL:-}` (empty = that default) |

The protocols are documented in [hub websocket API](../contracts/hub-websocket-api.md),
[hub REST API](../contracts/hub-rest-api.md), [camera node protocol](../contracts/camera-node-protocol.md),
[detector → dashboard Socket.IO](../contracts/detector-dashboard-socketio.md) and
[skysim viewer API](../contracts/skysim-viewer-api.md).

---

## 6. Environment configuration

### How values get into containers

1. **Interpolation (on the host, by Compose).** Compose replaces `${VAR:-default}` in `compose.yaml` with
   the value from the shell environment or from a `.env` file in the project directory (the repo root).
   If neither sets it, the default is used. By Compose's documented precedence the shell wins over `.env`
   (*not re-tested here*). `--env-file <path>` selects another file (the flag exists in
   `docker compose --help`).
2. **Injection.** A container only receives the variables listed under its `environment:` key. No service
   uses `env_file:`, so `.env` is **not** copied into containers. A variable only reaches a container
   through an `environment:` line that references it.
3. **Image defaults.** Each Dockerfile also sets `ENV` defaults (for example the hub's `STATE_DIR`, the
   node's `PORT=8000`, the consumer's `HUB_URL`). `environment:` overrides them. See [Dockerfiles](dockerfiles.md).

`.env` is git-ignored (`.gitignore`, rule added by the reorganization). No `.env` exists in the repo.
`.env.example` documents every variable, all commented out, all optional. Copy it to `.env` and
uncomment what you need. Never put real secrets in `.env.example`.

### The interpolated variables (all of them)

| Variable | Default in `compose.yaml` | Where it ends up | Reaches a container? |
|---|---|---|---|
| `HUB_URL` | `ws://hub:8765` | `detector` → env `HUB_URL` | yes, `detector` only (`consumer` and `detector-demo` use fixed values) |
| `DASHBOARD_URL` | `http://dashboard:5000` | `detector` → env `DASHBOARD_URL` | yes, `detector` only |
| `TORCH` | `none` | **build arg** of `detector` (`none` / `cpu` / `cuda`) | no, build time only. Needs a rebuild: `docker compose build detector` |
| `HUB_WS_URL` | `ws://hub:8765` | `dashboard` → env `HUB_WS_URL` | yes |
| `HUB_HTTP_URL` | `http://hub:8080` | `dashboard` → env `HUB_HTTP_URL` | yes |
| `DASHBOARD_SECRET_KEY` | `change-me` | `dashboard` → env **`SECRET_KEY`** (renamed) | yes |
| `WS_PUBLIC_URL` | empty | `hub` → env `WS_PUBLIC_URL` | yes |
| `OSM_USER_AGENT` | `custodes-camera-hub/1.0 (<maintainer contact address>)` | `hub` → env `OSM_USER_AGENT` | yes |
| `MAP_TILE_PROVIDER` | `osm` (`osm`, `carto-light`, `carto-dark`, `opentopo`, `esri-imagery`) | `hub` → env `MAP_TILE_PROVIDER` | yes |
| `HUB_STATE_VOLUME` | `camera-hub_hub-state` | Docker name of the `hub-state` volume | no, Compose only |
| `MOCK_DASHBOARD_PORT` | `5001` | host port of `mock-dashboard` | no, Compose only |
| `HUB_SCENE` | empty | `dashboard` → env `HUB_SCENE` | yes |
| `SKYSIM_SCENARIO` | `default` | `skysim` → env `SKYSIM_SCENARIO` ([Simulation scenarios](../running/simulation-scenarios.md)) | yes |
| `SKYSIM_MODE` | empty (the scenario decides) | `skysim` → env `SKYSIM_MODE` | yes |
| `SKYSIM_SCENE` | `/data/cameras/skysim-scene.json` | `skysim` → env `SKYSIM_SCENE` | yes |
| `LP_NUM_THREADS` | `4` | `skysim` → env `LP_NUM_THREADS` | yes |

The fixed (non-interpolated) environment per service is in `compose.yaml`. In short:

- hub: `CAMERAS_DIR=/data/cameras`, `VIDEO_DIR=/data/cameras/source_mp4`, `STATE_DIR=/data/state`,
  `HTTP_PORT=8080`, `WS_PORT=8765`, `JPEG_QUALITY=80`, `MAX_WIDTH=1280`, `HTTP_THREADS=64`, `LOG_LEVEL=INFO`.
- pi-mock-1/2: `CAMERA_ID`, `CAPTURE=file`, `FPS`, `QUALITY`, `MAX_WIDTH=960`.
- dashboard: `DASHBOARD_HOST=0.0.0.0`, `DASHBOARD_PORT=5000`, `VIDEO_FOLDER=/app/videos`.
- skysim: `LOG_LEVEL=INFO`.

Some optional settings are present only as **comments** in `compose.yaml`: hub `MAX_FPS`, `MAP_OFFLINE`,
`OSM_TILE_URL`, `MAP_ATTRIBUTION`; dashboard `HUB_ENABLED`. The hub reads them in
`services/camera-hub/app.py` (`Settings`) and `services/camera-hub/mapview.py`. The dashboard reads its
settings in `services/dashboard/config.py`.

> The default `OSM_USER_AGENT` in `compose.yaml` contains a personal contact address. Anyone else running
> the stack should set their own in `.env`. OpenStreetMap's tile policy needs a real contact, and
> `services/camera-hub/mapview.py` explains that tile servers answer 403 to a placeholder contact.

---

## 7. Ports

Ports are written as `"HOST:CONTAINER"` with no host IP, so Docker publishes them on **all host interfaces**
(Docker default, *inferred*). That makes them reachable from the LAN unless a firewall blocks them.

| Host port | Container port | Service | What it is |
|---|---|---|---|
| 8080 | 8080 | `hub` | console page + REST API (HTTP) |
| 8765 | 8765 | `hub` | websocket API (browser console, dashboard, detector, consumer) |
| 8001 | 8000 | `pi-mock-1` | camera node websocket |
| 8002 | 8000 | `pi-mock-2` | camera node websocket |
| 5000 | 5000 | `dashboard` | dashboard HTTP + Socket.IO |
| 6000-6003 | 6000-6003 | `skysim` (profile `sim`) | simulated camera websockets, one per camera URL port in `scenes/scene-1.json` |
| 8090 | 8090 | `skysim` (profile `sim`) | ground-truth web viewer |
| `${MOCK_DASHBOARD_PORT:-5001}` | 5000 | `mock-dashboard` (profile `detector-demo`) | stand-in dashboard |
| none | none | `detector`, `detector-demo`, `consumer`, `mock-hub` | outgoing connections only. `mock-hub` listens on 8765 inside the network only |

Inside the network, containers use the **container** port (`ws://pi-mock-1:8000`, not 8001). The
`EXPOSE` lines in the images match: hub `8080 8765`, camera-node `8000`, dashboard `5000`,
skysim `6000-6003 8090`. The detector, detector-demo and hub-consumer images expose nothing
(`docker image inspect`).

---

## 8. Volumes and bind mounts

### Named volume `hub-state`

```yaml
volumes:
  hub-state:
    name: ${HUB_STATE_VOLUME:-camera-hub_hub-state}
```

- Mounted at `/data/state` in `hub`. It holds `scenes.json`, the map tile cache and rasters (comment in
  `compose.yaml`). It is **persistent**. Its contents were not read during the reorganization.
- The explicit name keeps the volume that the old `camera_service/service` project (`camera-hub`) created
  and filled. Without it the root project would create a new, empty `custodes_hub-state`.
  `docker compose config` resolves the name to `camera-hub_hub-state`.
- The volume carries the label `com.docker.compose.project=camera-hub`, so Compose prints a
  **non-fatal warning** when the `custodes` project uses it, and then carries on with the data intact.
  This was verified with a probe volume:

  ```text
  volume "camera-hub_hub-state" already exists but was created for project "camera-hub" (expected "custodes"). Use `external: true` to use an existing volume
  ```

  This warning is expected and harmless. `external: true` was deliberately **not** used, because on a fresh
  machine, where the volume does not exist, Compose would then refuse to start instead of creating it.
- Setting `HUB_STATE_VOLUME` to another name starts the hub on an **empty** state (`.env.example`).
- `docker compose down -v`, `docker volume rm` and `docker volume prune` would delete the hub's scenes and
  cache. They are **DESTRUCTIVE**. Run them only with the owner's explicit approval, and never as routine
  cleanup.

### Bind mounts

| Service | Host source | Container target | Mode | Stateful? | In git? |
|---|---|---|---|---|---|
| `hub` | `./infra/cameras` | `/data/cameras` | `ro` | no: input (descriptor `cameras.json` + `source_mp4/camera_0..3.mp4`) | tracked |
| `pi-mock-1` | `./infra/cameras/source_mp4/camera_2.mp4` (file) | `/data/mock.mp4` | `ro` | no | tracked |
| `pi-mock-1` | `./services/camera-node/pose_mock_1.json` (file) | `/data/camera.json` | `ro` | no, but **live config**: edit it while running and the hub picks up the new aim (pose poll every 15 s, `config_interval` in `services/camera-hub/sources/remote_source.py`) | tracked |
| `pi-mock-2` | `./infra/cameras/source_mp4/camera_3.mp4` (file) | `/data/mock.mp4` | `ro` | no | tracked |
| `pi-mock-2` | `./services/camera-node/pose_mock_2.json` (file) | `/data/camera.json` | `ro` | no (live config, as above) | tracked |
| `dashboard` | `./services/dashboard/videos` | `/app/videos` | `ro` | no: optional per-camera clips (`VIDEO_FOLDER=/app/videos`) | folder git-ignored |
| `detector` | `./services/detector/config.yaml` (file) | `/app/config.yaml` | `ro` | no: read **once** at start. After editing, run `docker compose up -d --force-recreate detector` | tracked |
| `detector` | `./services/detector/debug` | `/app/debug` | rw | **yes**: snapshots for `viewer/debug_viewer.py` while `debug.enabled: true` (it is `true` in the committed `config.yaml`). Written by the container user uid 10001 | contains a tracked `latest.npz` (see limitations) |
| `consumer` | `./services/hub-consumer/captured` | `/captured` | rw | **yes**: one JSON per camera + JPEG frames, which grow without bound | git-ignored |
| `skysim` | `./services/skysim/config` | `/app/config` | rw | config: `sim_config.yaml` (image/objects settings apply live) and `scenarios/` | tracked |
| `skysim` | `./services/skysim/scenes` | `/app/scenes` | rw | input: `scene-1.json` | tracked |
| `skysim` | `./infra/cameras` | `/data/cameras` | `ro` | input: `skysim-scene.json`, the scene shared with the hub (`SKYSIM_SCENE`) | tracked |
| `skysim` | `./services/skysim/output` | `/app/output` | rw | **yes**: videos of the recorded scenarios (about 77 MB a minute each), truth log, probe output. The image runs as root, so files are root-owned | git-ignored |
| `detector-demo` | `./services/detector/config.yaml` (file) | `/app/config.yaml` | `ro` | no | tracked |

All bind-mount sources existed at verification time, and single-file mounts are files (checked by the smoke
test and by `ls`). `services/dashboard/videos/`, `services/hub-consumer/captured/` and
`services/skysim/output/` are git-ignored, so a fresh clone does not have them. Compose's short volume
syntax then creates the missing directory on the host, root-owned (*inferred* from Compose behaviour, not
tested on a fresh clone).

---

## 9. depends_on, health checks and readiness

### depends_on

| Service | Depends on | Condition |
|---|---|---|
| `dashboard` | `hub` | `service_started` |
| `detector` | `hub` | `service_started` |
| `consumer` | `hub` | short form → `service_started` (resolved by `docker compose config`) |
| `detector-demo` | `mock-hub`, `mock-dashboard` | short form → `service_started` |

No `depends_on` uses `service_healthy`. The detector does **not** depend on the dashboard. The hub does
not depend on the nodes or on skysim.

### Health checks

Only two images define a `HEALTHCHECK`. `compose.yaml` adds none and overrides none
(`docker image inspect custodes-isolated/<name>:latest`):

| Image | Test | Interval / timeout / start period / retries | Source |
|---|---|---|---|
| `camera-hub` | `curl -fsS http://localhost:8080/api/health \|\| exit 1` | 30 s / 5 s / 30 s / 3 | `services/camera-hub/Dockerfile` |
| `skysim` | `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/state', timeout=4)"` | 30 s / 5 s / 90 s / 3 (default) | `services/skysim/Dockerfile` |

`camera-node`, `custo-web`, `detector`, `detector-demo` and `hub-consumer` have no health check, so
`docker compose ps` shows them as plain `running`.

### Startup order vs actual readiness

`service_started` only means the dependency's container was started. It does not mean the dependency
accepts connections. Each client copes with that by retrying:

| Client → server | Behaviour while the server is not ready or goes away | Evidence |
|---|---|---|
| hub → camera node / skysim | `RemoteFrameSource` reconnects with backoff from 1 s, doubling to 30 s; `ping_interval=20`; clock sync every 60 s; pose poll every 15 s. Cameras show `reconnecting`. The hub runs fine with no node at all | `services/camera-hub/sources/remote_source.py` (backoff ~lines 85-116) |
| dashboard → hub | `HubClient` retries every `HUB_RECONNECT_S` (default 5 s). `/api/hub` reports `connected` / `last_error`. The dashboard runs without the hub (`HUB_ENABLED=0`, or simply disconnected) | `services/dashboard/hub_client.py` (line ~135), `services/dashboard/config.py` (lines 70-75) |
| detector → hub | Reconnects forever: `hub.reconnect_min_s` 1 → `reconnect_max_s` 30, doubling | `services/detector/detector/hub_client.py` (lines ~53-75), `services/detector/config.yaml` (lines 100-101) |
| detector → dashboard | Socket.IO output retries from `retry_s` 1 s, doubling to 30 s | `services/detector/detector/outputs/base.py` (line 47, lines 104-134) |
| hub console (browser) → hub websocket | 1 s, doubling to 15 s | `services/camera-hub/static/app.js` (lines 160-162) |
| consumer → hub | **No reconnect loop in code.** One `websockets.connect(...)`; if it fails, or the connection drops, the process exits. It comes back only through the container restart policy `restart: unless-stopped` (*inferred* from code, not exercised) | `services/hub-consumer/consumer.py` (`run`) |
| detector-demo → mock-hub / mock-dashboard | Same detector loops as above. The stand-ins have **no restart policy**: if one exits, it stays down | `compose.yaml` |

So `docker compose up -d` can start everything at once. The order does not have to be right, because the
services connect as soon as their peers listen. `docker compose up --wait` exists (`docker compose up --help`)
and waits for health checks, but it is *not verified* with this stack. More detail:
[Startup dependencies](../architecture/startup-dependencies.md) and [Startup scenarios](startup-scenarios.md).

---

## 10. External dependencies

What the stack needs from outside the Compose network:

| Dependency | Who uses it | Notes / evidence |
|---|---|---|
| Map tile servers: `tile.openstreetmap.org` by default; presets for `basemaps.cartocdn.com`, `tile.opentopomap.org`, `server.arcgisonline.com`; or any `OSM_TILE_URL` | `hub` (server side, for its rendered map views) | `services/camera-hub/mapview.py` (`TILE_PROVIDERS`, rate limit `MAP_TILE_MIN_INTERVAL` 0.5 s). Tiles are cached in `hub-state`. `MAP_OFFLINE: 1` (commented in `compose.yaml`) never fetches tiles |
| Browser CDNs: `unpkg.com` (maplibre-gl, deck.gl), `cdn.socket.io` (4.7.5), Google Fonts, CARTO GL style, AWS terrarium elevation tiles | the **viewer's browser** when it opens the dashboard | `services/dashboard/templates/index.html`, `services/dashboard/static/js/dashboard.js`. Without internet access in the browser the dashboard map does not load (*inferred*) |
| `unpkg.com` | the browser, for the hub console page | `services/camera-hub/templates/dashboard.html` |
| Dashboard WMS default `https://ahocevar.com/geoserver/wms` | dashboard (`GEOSERVER_WMS_URL`) | `services/dashboard/config.py`. Who calls it, the browser or the server: *Unknown / needs verification* |
| Physical Raspberry Pi nodes | `hub` connects out to `ws://<pi-address>:8000` (the camera-node image on the Pi with `CAPTURE=picamera2` or `usb`) | `compose.yaml` comment, `services/camera-node/build_for_pi.sh`. That a bridge-network container reaches LAN addresses through the host's NAT is Docker's default (*inferred*). A real Pi was *not verified* |
| Peers running natively on the host (`python app.py`, `run.sh`) | `detector` → `HUB_URL=ws://host.docker.internal:8765`, `DASHBOARD_URL=http://host.docker.internal:5000`; `dashboard` → `HUB_WS_URL=ws://host.docker.internal:8765`, `HUB_HTTP_URL=http://host.docker.internal:8080` | `extra_hosts: host.docker.internal:host-gateway` on those two services; `.env.example`. Start only the container with `docker compose up -d --no-deps detector` (or `dashboard`) |
| Build time: Docker Hub base images (`python:3.11/3.12-slim*`, `ubuntu:24.04`), PyPI, `download.pytorch.org` (only `TORCH=cpu`) | `docker compose build` | `services/*/Dockerfile` |

On the host itself, a peer is never `localhost` from inside a container (see [section 5](#5-network-and-service-name-dns)).
A natively run hub can use the `ws://127.0.0.1:600x` URLs in `services/skysim/scenes/scene-1.json`.
A hub in the project must use `ws://skysim:600x`, because skysim takes only the **port** from each URL. In `compose.yaml` both use `infra/cameras/skysim-scene.json`, which already has those URLs (see [skysim](../services/skysim.md)).

---

## 11. Development overlay (`compose.dev.yaml`)

```bash
docker compose -f compose.yaml -f compose.dev.yaml up --build
docker compose -f compose.yaml -f compose.dev.yaml restart dashboard   # after editing code
```

| Service | Change | Effect |
|---|---|---|
| `dashboard` | bind mount `./services/dashboard:/app` + `PYTHONDONTWRITEBYTECODE: "1"` | the source tree replaces the copy baked into the image, with no root-owned `__pycache__` in it. **There is no reloader**: restart the service after an edit. `/app/videos` is still mounted read only on top |
| `hub` | `LOG_LEVEL: DEBUG`; optional `./research/detection_service/src:/app/src:ro` left **commented** | debug logs; the geometry-library mount stays opt-in (`services/camera-hub/README.md`, "Using your own project code") |
| `skysim` | `LOG_LEVEL: DEBUG` | debug logs |

The overlay does **not** change the hub's volumes. A development run uses the real, persistent
`camera-hub_hub-state`. To experiment without touching it, use the isolated overlay instead. More:
[Docker development](docker-development.md), [Development workflow](development-workflow.md).

---

## 12. Isolated overlay (`infra/compose.isolated.yaml`)

```bash
docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated \
    --profile sim --profile demo up -d --build
# stop (tmpfs only, nothing persistent):
docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated down
```

Always pass **both** `-f` files **and** `-p custodes-isolated`. Without them the command acts on the real
`custodes` project.

| What | How | Why |
|---|---|---|
| container names | `container_name: !reset null` | no clash with `camera-hub`, `custo-web`, `skysim`, ... |
| host ports | `ports: !reset []` (hub, pi-mocks, dashboard, skysim, mock-dashboard) | no clash with 5000/8080/8765/6000-6003/8090/5001. Reach services with `docker compose ... exec <svc> ...` (`config` shows 0 published ports) |
| images | `custodes-isolated/<name>:latest` | building does not retag the images a live deployment uses |
| hub state | `volumes: !override` → `./infra/cameras:ro` + **tmpfs** `/data/state` | never touches `camera-hub_hub-state` |
| detector debug, consumer captures, skysim output | tmpfs `/app/debug`, `/captured`, `/app/output` | nothing written to bind-mounted folders |
| skysim config, scenes | mounted `:ro` | read only |
| `hub-state` volume | renamed `custodes-isolated_hub-state` | safety net. No service mounts it any more, so the resolved config omits it |
| network | `custodes-isolated_default` | separate DNS namespace, same service names |

Every bind mount left in the isolated project is read only. `tests/smoke/compose-smoke.sh` runs this way,
and the results are in [Testing](testing.md).

---

## 13. What changed from the four old Compose projects

Before 2026-11-01 there were four separate Compose files: `camera_service/service/docker-compose.yml`
(project `camera-hub`), `dashboard_service/service/build/docker-compose.yml`,
`detector/detection-service/docker-compose.yml` and `simulator/skysim/docker-compose.yml`. They are still
in git history. The pre-move wiring is in [Service dependency map](../architecture/service-dependency-map.md),
and the full account is in [Reorganization report](../architecture/reorganization-report.md).

| Before | Now |
|---|---|
| four projects, four networks; the stack needed several `docker compose` runs | one project `custodes`, one network `custodes_default` |
| detector used `network_mode: host`, `HUB_URL` default `ws://127.0.0.1:8765`, `DASHBOARD_URL` default `http://dashboard:5000` (unresolvable on the host network) | detector on the project network: `ws://hub:8765`, `http://dashboard:5000`; host-run peers through `host.docker.internal` |
| dashboard service `web` reached the hub through `ws://host.docker.internal:8765` | service renamed `dashboard` (container `custo-web` kept), so the detector's `http://dashboard:5000` resolves; hub reached as `ws://hub:8765` |
| detector stand-ins `hub` / `dashboard` in profile `demo` on network `cameras`, unreachable from the host-network detector | `mock-hub`, `mock-dashboard`, `detector-demo` in profile `detector-demo`; stand-in dashboard on host port 5001 |
| skysim in its own project | profile `sim`; reached as `ws://skysim:6000..6003` |
| consumer in profile `demo` (camera project) | unchanged profile `demo`; the image builds now (`services/hub-consumer/requirements.txt` was missing) |
| dashboard build context `build/` (could not build) | Dockerfile at `services/dashboard/` root |
| volume `hub-state` of project `camera-hub` | the same volume, named explicitly `camera-hub_hub-state` |
| a separate `.env.example` for the detector | one root `.env.example` |

**Transition state (2026-11-01):** two containers from the old layout were still running untouched:
`skysim` (project `skysim`) and `detection-service-detector-1` (project `detection-service`,
`network_mode: host`). Temporary untracked symlinks `simulator/skysim` and `detector/detection-service`
keep their bind-mount paths valid. While the old `skysim` runs, `docker compose --profile sim up` in this
project fails with a container-name conflict (and host ports 6000-6003/8090 are taken). Replacing those
containers needs the owner's approval. The steps are in the [Reorganization report](../architecture/reorganization-report.md).

---

## 14. Known limitations

- **`detector:latest` is built by two services.** `detector` (with `TORCH=${TORCH:-none}`) and
  `detector-demo` (no build args, so `TORCH=none`) both build `detector:latest` from the same target. With
  `TORCH=cpu|cuda` and the `detector-demo` profile enabled, whichever builds last owns the tag
  (*inferred* from `compose.yaml`, not tested).
- **The consumer does not reconnect by itself.** It relies on `restart: unless-stopped` (section 9).
- **The detector writes into a tracked file.** `debug.enabled: true` is committed, and the
  `./services/detector/debug` mount contains the tracked `services/detector/debug/latest.npz`. A running
  detector rewrites it, so it shows up as modified in `git status`. The folder is owned by uid 10001.
- **Single-file bind mounts** (`pose_mock_*.json`, `config.yaml`, mp4s) follow the file's inode. An editor
  that saves by replacing the file may leave the container on the old content (*inferred*, standard Docker
  behaviour). Edit in place, or recreate the service.
- **Published ports bind to all interfaces.** The dashboard's `SECRET_KEY` defaults to `change-me`. Set
  `DASHBOARD_SECRET_KEY` on any shared network.
- **`hub` has no `host.docker.internal` entry**, so a containerized hub cannot reach camera sources that run
  natively on the host by that name (*inferred* from `compose.yaml`; on Linux the name is not defined
  without `extra_hosts`).
- The dashboard map and the hub console depend on internet CDNs in the browser (section 10).

## 15. Unverified / open questions

- The real stack on host ports with the real `hub-state` volume. It was not started, to avoid writing
  persistent data and to avoid clashing with the live `skysim` container. Only the isolated project was run.
- `TORCH=cpu` / `TORCH=cuda` builds and the commented GPU `deploy:` block.
- A physical Raspberry Pi node (`build_for_pi.sh` deploy not run).
- Whether naming a profiled service after `up` *without* `--profile` enables its profile. Pass `--profile`
  explicitly, as `compose.yaml` does.
- `docker compose up --wait` behaviour with this stack.
- Whether the `GEOSERVER_WMS_URL` default is called by the browser or by the server.

## Evidence

`compose.yaml`, `compose.dev.yaml`, `infra/compose.isolated.yaml`, `.env.example`, `.gitignore`,
`services/camera-hub/Dockerfile`, `services/camera-node/Dockerfile`, `services/dashboard/Dockerfile`,
`services/detector/Dockerfile`, `services/hub-consumer/Dockerfile`, `services/skysim/Dockerfile`,
`services/camera-hub/app.py` (`Settings`), `services/camera-hub/mapview.py`,
`services/camera-hub/sources/remote_source.py`, `services/camera-hub/static/app.js`,
`services/dashboard/config.py`, `services/dashboard/hub_client.py`, `services/detector/config.yaml`,
`services/detector/detector/hub_client.py`, `services/detector/detector/outputs/base.py`,
`services/hub-consumer/consumer.py`, `tests/smoke/compose-smoke.sh`; commands `docker compose config`,
`docker compose --profile <p> config --services`, `docker image inspect custodes-isolated/<name>:latest`;
old Compose files via `git show HEAD:<path>`.

Back to [Operations](README.md) · [Home](../00-home.md)
