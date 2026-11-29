---
type: service
status: current
confidence: verified
service_id: camera-node
---
# Service: Camera node (Raspberry Pi)

> **Layout (2026-11-01):** moved from `camera_service/service/pi/` to `services/camera-node/`. In the root `compose.yaml` the same image runs twice as the mp4-backed mocks `pi-mock-1` and `pi-mock-2`. See [Reorganization report](../architecture/reorganization-report.md).

## Purpose and responsibilities

Runs on (or stands in for) one camera. Captures frames, stamps each with its capture time, and serves them over one WebSocket to the [camera hub](camera-hub.md), which is the client. Reports its own pose from a JSON file that is re-read when it changes on disk. The node never needs to know the hub's address.

It does not register itself with the hub: an operator adds its URL to a hub scene (console or REST).

## Internal architecture

Single file `services/camera-node/pi_camera_node.py` (protocol summary in its module docstring).

| Component        | Symbol                                                           | Role                                                                                                                                                                                                             |
| ---------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Capture backends | `PiCamera2Capture`, `UsbCapture`, `FileCapture` (base `Capture`) | `picamera2`: CSI camera, timestamp from `SensorTimestamp` (`clock: sensor_monotonic`); `usb`: V4L2 through OpenCV, wall clock right after `grab()`; `file`: loops an mp4, wall clock plus `media_pts` and `loop` |
| Backend choice   | `build_capture`                                                  | `CAPTURE=auto` tries `picamera2`, `usb`, `file` in that order; a named backend is tried alone. No backend → `RuntimeError("no capture backend available -> ...")` and the process exits                          |
| Capture loop     | `Grabber._loop`                                                  | one loop shared by every client; idles when nobody is connected unless `--always-capture`; downscales to `--max-width`; encodes `jpeg` (default), `png` or `raw`; paces to `fps`                                 |
| Fan-out          | `Grabber.subscribe`                                              | per-client `asyncio.Queue(maxsize=2)`, oldest frame dropped when full                                                                                                                                            |
| Pose             | `Grabber.config`                                                 | reads `--config-file` again when its mtime changes; CLI/env values fill only missing keys; warns about ENU-only `position`                                                                                       |
| WebSocket server | `serve`                                                          | `websockets.serve(..., ping_interval=20, ping_timeout=20, max_size=2**23)`; on connect sends `hello` (role `camera_node`)                                                                                        |
| Address hints    | `_reachable_urls`                                                | logs URLs to hand the hub ("give the hub: ...")                                                                                                                                                                  |

Ops handled (`serve.handler`): `time_sync` → `time_sync_reply` (`t1`, `t2`, `t3`, `monotonic`); `hello` (may set `fps`/`quality`) → `hello`; `set` → `ok`; `get_config` → `config`; `ping` → `pong`. Binary frames: 4-byte big-endian header length, JSON header (`camera_id`, `seq`, `ts`, `ts_source: "sensor"`, `ts_error`, `media_pts`, `width`, `height`, `channels`, `format`, `extra`, `payload_bytes`, `frame_bytes`), then the image bytes (`pack_frame`).

The hub's `hello` and `set` change the shared grabber's `fps`/`quality`, so the rate a node actually produces is the one the hub asks for, not necessarily the `FPS` it was started with (from code).

## Source entry points

- Process: `python pi_camera_node.py` (Dockerfile `CMD`, `WORKDIR /app`). Only `pi_camera_node.py` and `requirements.txt` are copied into the image.
- Dependencies: `services/camera-node/requirements.txt`: `opencv-python-headless`, `numpy`, `websockets`, unpinned (pins suggested in comments). `picamera2` comes from apt (`python3-picamera2`), not pip.
- Pose files: `services/camera-node/pose_mock_1.json`, `pose_mock_2.json` (mounted by Compose), `camera.json` (sample, same content as `pose_mock_1.json`, not used by Compose).
- Build helpers: `services/camera-node/build_pi.sh`, `services/camera-node/build_for_pi.sh` (see [Docker build](#docker-build)).

## Dependencies on other services

- **None** at startup or runtime: the node is a server only. `pi-mock-1`/`pi-mock-2` have no `depends_on`.
- Clients: the hub's `RemoteFrameSource` (`services/camera-hub/sources/remote_source.py`), the dev tool `tools/yolo-viewer/yolo_ws_viewer.py`, and the tests `tests/integration/test_reconnect.py` and `tests/integration/integration_test.sh`.
- [skysim](skysim.md) re-implements the same protocol (`services/skysim/skysim/node_server.py`); a protocol change must be mirrored there.

## Protocols and contracts

| Direction    | Other service                                   | Contract                                                                                                                                   | Evidence                                        |
| ------------ | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------- |
| In (server)  | [Camera hub](camera-hub.md) `RemoteFrameSource` | [Camera node protocol](../contracts/camera-node-protocol.md)                                                                               | `pi_camera_node.py:serve`                       |
| Out (frames) | Hub                                             | [Camera frame envelope](../contracts/camera-frame-envelope.md) (node side: `ts_source: "sensor"`; the hub re-stamps as `sensor_corrected`) | `pi_camera_node.py:pack_frame`, `Grabber._loop` |
| In (server)  | YOLO viewer dev tool                            | same protocol                                                                                                                              | `tools/yolo-viewer/yolo_ws_viewer.py`           |
| In (file)    | Operator                                        | pose JSON (`gps_camera_position`, `azimuth`, `elevation`, `fov_degrees`, `width`, `height`, `distance`)                                    | `Grabber.config`, `pose_mock_*.json`            |

## Environment variables and flags

Each flag defaults to an environment variable (`parse_args`). The Dockerfile sets some defaults with `ENV`.

| Flag | Env | Code default | Image `ENV` | `pi-mock-1` / `pi-mock-2` |
|---|---|---|---|---|
| `--camera-id` | `CAMERA_ID` | host name | `pi_camera` | `pi_mock_1` / `pi_mock_2` |
| `--host` | `HOST` | `0.0.0.0` | `0.0.0.0` | — |
| `--port` | `PORT` | `8000` | `8000` | — |
| `--capture` | `CAPTURE` | `auto` (`auto`, `picamera2`, `usb`, `file`) | `auto` | `file` |
| `--device` | `DEVICE` | `0` (index or `/dev/videoN`) | — | — |
| `--file` | `FILE` | `/data/mock.mp4` | `/data/mock.mp4` | mounted mp4 |
| `--width` / `--height` | `WIDTH` / `HEIGHT` | `1280` / `720` | `1280` / `720` | — |
| `--max-width` | `MAX_WIDTH` | `1280` | `1280` | `960` |
| `--fps` | `FPS` | `15` | `15` | `10` / `8` |
| `--quality` | `QUALITY` | `80` | `80` | `80` / `75` |
| `--format` | `FORMAT` | `jpeg` (`jpeg`, `png`, `raw`) | — | — |
| `--config-file` | `CONFIG_FILE` | none | `/data/camera.json` | mounted pose file |
| `--azimuth`, `--elevation`, `--fov`, `--distance` | `AZIMUTH`, `ELEVATION`, `FOV`, `DISTANCE` | none | — | — |
| `--gps` | `GPS` | none (`'lat,lon,alt'`) | — | — |
| `--always-capture` | `ALWAYS_CAPTURE` (`1`/`true`/`yes`) | off | — | — |
| — | `LOG_LEVEL` | `INFO` | — | — |

- Image-only: `PYTHONPATH=/usr/lib/python3/dist-packages` (so the slim image's Python sees apt's `picamera2`), `PYTHONUNBUFFERED=1`.
- None of the node variables is read from the root `.env`; the mock values are literals in `compose.yaml`.
- No `--position` flag exists (checked against `parse_args`), although `services/camera-hub/README.md` mentions one.

## Ports

| Port | Protocol | Inside the container | Host (`compose.yaml`) | Reached from the hub container as |
|---|---|---|---|---|
| 8000 | WebSocket | `PORT` | `pi-mock-1`: `8001:8000`; `pi-mock-2`: `8002:8000` | `ws://pi-mock-1:8000`, `ws://pi-mock-2:8000` |

- `EXPOSE 8000`. No port is published with `infra/compose.isolated.yaml`.
- From a native hub on the host: `ws://localhost:8001` / `ws://localhost:8002`.

## Docker network and DNS

- Network `custodes_default`; DNS names are the service names `pi-mock-1` and `pi-mock-2` (hyphens). The camera ids are `pi_mock_1` and `pi_mock_2` (underscores); do not mix them up in URLs.
- Container names `pi-mock-1`/`pi-mock-2` were kept from the old project.
- In a container, the "give the hub" log line built by `_reachable_urls` uses `socket.gethostname()`. Under Compose that host name is normally the container id, not the service name (inferred; Compose sets no `hostname:` here). Use the service name.

## Persistent state, volumes and bind mounts

Stateless. Compose mounts two read-only single files per mock:

| Service | Source | Target |
|---|---|---|
| `pi-mock-1` | `./infra/cameras/source_mp4/camera_2.mp4` | `/data/mock.mp4` (`ro`) |
| `pi-mock-1` | `./services/camera-node/pose_mock_1.json` | `/data/camera.json` (`ro`) |
| `pi-mock-2` | `./infra/cameras/source_mp4/camera_3.mp4` | `/data/mock.mp4` (`ro`) |
| `pi-mock-2` | `./services/camera-node/pose_mock_2.json` | `/data/camera.json` (`ro`) |

- All four sources exist and are files (verified 2026-11-01).
- Editing a pose file on the host while the container runs is picked up by the mtime check, and then by the hub's pose poll (every 15 s). Editors that save by writing a new file and renaming it replace the inode, and a single-file bind mount keeps showing the old file. Edit in place, or recreate the container (inferred from Docker bind-mount semantics, not tested here).

## Required external hardware and software

- **`picamera2`** (Raspberry Pi CSI camera module): arm64 Raspberry Pi OS/Debian with `python3-picamera2` from apt. The Dockerfile installs it when apt has it and silently installs without it otherwise (amd64). In a container it also needs the host's libcamera devices: `--device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro` (Dockerfile comment).
- **`usb`**: any V4L2 camera OpenCV can open; pass `--device /dev/videoN` (or an index) and map the device into the container.
- **`file`**: an mp4 file; no hardware. This is what the Compose mocks use (`infra/cameras/source_mp4/camera_2.mp4`, `camera_3.mp4`).
- Clock: the hub corrects device clocks through `time_sync` (NTP-style), so a node without NTP still produces usable `ts` (see [Camera node protocol](../contracts/camera-node-protocol.md)).

## Docker build

See [Dockerfiles](../operations/dockerfiles.md).

```bash
# from the repository root
docker compose build pi-mock-1                         # -> camera-node:latest (pi-mock-2 uses the same image)
docker build -t camera-node:latest services/camera-node
services/camera-node/build_pi.sh                       # docker build -t camera-node for this machine's architecture
```

- Base `python:3.11-slim-bookworm` (3.11 on purpose: Debian's `python3-picamera2` is built for that interpreter, per `services/camera-hub/Dockerfile` comment). apt: `libgl1`, `libglib2.0-0`, `python3-picamera2` when available.
- Runs as root (no `USER`); no `HEALTHCHECK`. Image size 591 MB (amd64 isolated build, 2026-11-01). `Cmd`, `WorkingDir`, `User`, `ExposedPorts` and the `/app` file list are identical to the pre-move `camera-node:latest` (environment differs only in the base image's `PYTHON_VERSION`/`PYTHON_SHA256`).
- `services/camera-node/build_for_pi.sh` cross-builds with `docker buildx build --platform linux/arm64 -t camera-node:arm64 --load` and then pipes `docker save` over **ssh to a hard-coded developer host**. Edit the ssh target before using it. Both scripts now work from any directory (`$(dirname "$0")`). Not run during verification.

## Standalone startup

All scenarios: [Startup scenarios](../operations/startup-scenarios.md), [Docker commands](../operations/docker-commands.md).

**With Compose** (from the repository root):

```bash
docker compose up -d --build pi-mock-1 pi-mock-2   # the mocks alone (no depends_on)
docker compose up -d --no-deps pi-mock-1           # same; --no-deps changes nothing for a service without dependencies
docker compose logs -f pi-mock-1
```

**Docker on a Pi** (from `services/camera-hub/README.md`, "Raspberry Pi node"):

```bash
docker run -d --restart unless-stopped -p 8000:8000 \
  --device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro \
  -e CAMERA_ID=pi_roof -e FPS=15 camera-node
```

Add `-v /path/to/pose.json:/data/camera.json:ro` to report a pose.

**Natively** (no Docker):

```bash
# on a Pi
sudo apt install -y python3-picamera2
pip install websockets opencv-python-headless numpy
python3 pi_camera_node.py --camera-id pi_roof --port 8000 --fps 15 --config-file /etc/camera-pose.json

# on a laptop, from the repository root, looping a sample mp4
python3 services/camera-node/pi_camera_node.py --camera-id pi_test --port 8000 --capture file \
  --file infra/cameras/source_mp4/camera_2.mp4 --fps 10 --max-width 640 \
  --config-file services/camera-node/camera.json
```

- Outside a container, pass `--file`: the default `/data/mock.mp4` normally does not exist on a host.
- Port 8000 on the host does not clash with the Compose mocks (they publish 8001/8002), but `tests/integration/integration_test.sh` also uses 8000.
- Then add the node to a hub scene with its URL as the hub sees it (see [Camera hub, Standalone startup](camera-hub.md#standalone-startup)).

## Tests and health verification

- No `HEALTHCHECK`. A healthy node logs `capture backend: <name>` and `camera node <id> listening on ws://0.0.0.0:8000` (`docker compose logs pi-mock-1`).
- Protocol check from the hub container (what `tests/smoke/compose-smoke.sh` does; it prints `hello camera_node`):

```bash
docker compose exec -T hub python -c 'import asyncio,json,sys,websockets
async def m(u):
    async with websockets.connect(u, open_timeout=10) as ws:
        d=json.loads(await asyncio.wait_for(ws.recv(),10)); print(d.get("op"), d.get("role"))
asyncio.run(m(sys.argv[1]))' ws://pi-mock-1:8000
```

| Test | Result (2026-11-01) |
|---|---|
| `tests/smoke/compose-smoke.sh` (isolated) | passed: `pi-mock-1` sees its mp4 and pose file as files; hub → `ws://pi-mock-1:8000` and `ws://pi-mock-2:8000` `hello` with role `camera_node`; a remote camera added over REST receives frames with `ts_source` `sensor_corrected` |
| `python tests/integration/test_reconnect.py` (starts this node as a subprocess on port 8123, `--capture file`) | 12/12 passed |
| `bash tests/integration/integration_test.sh` (node on port 8000) | node starts from the new path; the REST add step fails with 405 (wrong hub route, pre-existing) |

Not verified: a real Raspberry Pi, the `picamera2` and `usb` backends, `build_for_pi.sh`.

## Troubleshooting

| Symptom | Likely cause | What to check / do |
|---|---|---|
| Container restarts in a loop; log `no capture backend available -> ...` | no backend could open (no camera, wrong `FILE`, `picamera2` missing on amd64) | Force `CAPTURE=file` with a valid `FILE`, or map the camera device. |
| `backend picamera2 unavailable` warnings with `CAPTURE=auto` | normal on amd64 or without a CSI camera | Harmless when a later backend opens. |
| `video file not found` / `cannot open ...` | mount source missing or wrong | `docker compose exec pi-mock-1 sh -c 'test -f /data/mock.mp4 && echo ok'`. |
| Hub camera stays `reconnecting` | wrong URL from the hub's point of view | Compose hub: `ws://pi-mock-1:8000`; native hub: `ws://localhost:8001`; a real Pi: `ws://<pi address>:8000`. |
| Hub ignores the node's pose; node logs `config has 'position' ... but no GPS` | old ENU pose file | Use `gps_camera_position: [lat, lon, alt]`. |
| Pose edit not picked up | file replaced instead of edited (single-file mount), or hub poll not yet due (15 s) | See the note under the volumes table. |
| Node CPU idle, no frames | nobody connected | Expected; `ALWAYS_CAPTURE=1` keeps capturing. |
| Frame rate differs from `FPS` | the hub's `hello`/`set` overrides it | Change the camera's fps in the hub. |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Camera pose update from a node](../flows/camera-pose-update.md)
- Running it without Docker: [Local development](../operations/local-development.md)

## Change impact

- A protocol change must be mirrored in [skysim](skysim.md) (`services/skysim/skysim/node_server.py`) and in the hub's `services/camera-hub/sources/remote_source.py`.
- `tests/integration/test_reconnect.py` runs this file as a subprocess; keep its flags stable.

## Known limitations

- `requirements.txt` is unpinned, so rebuilds can pick newer OpenCV/numpy/websockets.
- `tools/yolo-viewer/run-yolo.sh` hard-codes a private LAN address for a node; treat it as developer-local.
- `build_for_pi.sh` hard-codes the ssh user and host of the developer's Pi.

## Unverified

- Real Pi deployment details (host, network, NTP) are not described in any config. Unknown.
- Behaviour of the `picamera2` and `usb` backends after the move (not run; the code was moved byte-identically).
