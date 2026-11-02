---
type: service
status: current
confidence: verified
service_id: hub-consumer-example
---
# Service: Example hub consumer

> **Layout (2026-11-01):** moved from `camera_service/service/consumer/` to `services/hub-consumer/`. Compose service `consumer`, profile `demo`, in the root `compose.yaml`. The image could not be built before the move (its Dockerfile copied a `requirements.txt` that did not exist); `services/hub-consumer/requirements.txt` was added. See [Reorganization report](../architecture/reorganization-report.md).

## Purpose and responsibilities

Reference downstream client of the [camera hub](camera-hub.md). It connects to the hub WebSocket API, lists scenes and cameras, subscribes, prints per-camera statistics (sequence, timestamp, end-to-end lag) and can save every frame to disk. It is a demo, not part of the production path, and nothing depends on it.

## Internal architecture

Single file `services/hub-consumer/consumer.py`, one asyncio task (`run`):

1. `websockets.connect(url, max_size=32 MiB)`; reads the hub's `welcome` and prints it.
2. Sends `{"op": "list"}` and prints the `cameras` reply (scenes, camera positions, aim, stream state).
3. Sends `{"op": "subscribe", "payload": "jpeg", "cameras": "*" | [ids], "fps": ...}`.
4. Loop: text messages `camera_info` (prints the scene descriptor; with `--save-dir` also writes `<save-dir>/<camera_id>.json`), `subscribed`/`unsubscribed`/`registry_event`/`error`/`ok` (printed); binary frames are decoded by `unpack_frame` (4-byte length + JSON header + JPEG). Lag = now − `ts`, kept in a bounded `deque(maxlen=5000)` per camera; a line is printed every `--print-every` frames; with `--save-dir` each frame is written as `<save-dir>/<camera key>/<ts with 3 decimals>.jpg`, so the file name is the capture time.
5. Prints `no data for 30s` when nothing arrives for 30 s; stops after `--duration` seconds and prints a summary.

The camera key in frame headers is the hub's camera uid (`cam_...`); see the "Names may repeat across scenes" section of `services/camera-hub/README.md`.

**No reconnect logic.** There is one connection; a failed connect or a closed socket ends the process with an exception (code reading, `run`). Under Compose the `restart: unless-stopped` policy starts it again.

## Source entry points

- Process: `python consumer.py --all` (Dockerfile `CMD`); Compose overrides it with `python consumer.py --all --save-dir /captured --print-every 50`.
- Dependencies: `services/hub-consumer/requirements.txt` (`websockets==17.0.1`).
- Copies elsewhere (not this file): `services/camera-hub/consumer.py` differs by one line (the welcome print). `services/detector/tests/consumer.py` is byte-identical to the hub-folder copy (checked with `cmp`, 2026-11-01), so the detector tests exercise that copy, not this one. See [Duplicated code](../architecture/code-copies.md).

## Dependencies on other services

- Requires the [camera hub](camera-hub.md) WebSocket API. In `compose.yaml`, `depends_on: [hub]` (condition `service_started`), so `docker compose --profile demo up consumer` also starts `hub`.
- Frames arrive only for cameras that are live in the hub (mp4 cameras from `infra/cameras/`, or remote cameras added to a scene).

## Protocols and contracts

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md) (`list`, `subscribe`, `welcome`, `cameras`, `camera_info`, `registry_event`) | `consumer.py:run` |
| In (frames) | Hub | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `consumer.py:unpack_frame` |

## Environment variables and flags

| Flag | Env | Code default | Image / Compose |
|---|---|---|---|
| `--url` | `HUB_URL` | `ws://localhost:8765` | image `ENV HUB_URL=ws://hub:8765`; Compose `HUB_URL: ws://hub:8765` (literal) |
| `--save-dir` | `SAVE_DIR` | none (frames not saved) | Compose command `--save-dir /captured` |
| `--cameras ID ...` | — | `[]` | — |
| `--all` | — | off; forced on when no `--cameras` is given | Compose `--all` |
| `--fps` | — | none (no client-side limit) | — |
| `--duration` | — | none (runs until stopped) | — |
| `--print-every` | — | `25` | Compose `50` |

- `HUB_URL` in the root `.env` does **not** affect this service: `compose.yaml` sets the consumer's `HUB_URL` as a literal. The `.env` `HUB_URL` is the detector's.
- Image-only: `PYTHONUNBUFFERED=1`.

## Ports

None. The consumer listens on nothing.

## Docker network and DNS

- Network `custodes_default`; it reaches the hub as `ws://hub:8765`.
- Its own DNS name (`consumer`, container `camera-consumer`) is not used by anything.

## Persistent state, volumes and bind mounts

| Mount | Target | Mode | Notes |
|---|---|---|---|
| `./services/hub-consumer/captured` (bind) | `/captured` | rw | frames and per-camera JSON; ignored by Git (`.gitignore`: `services/hub-consumer/captured/`) and by the image (`.dockerignore`) |

- In Compose the consumer saves **every frame of every camera** there, with no size limit or rotation, so the folder grows for as long as the container runs. Clean it up by hand when needed (its contents are runtime data).
- The image runs as root (no `USER`), so files written through the bind mount are likely owned by root on the host (inferred).
- `infra/compose.isolated.yaml` replaces `/captured` with a tmpfs.

## Required external hardware and software

None. A reachable hub and Python 3 with `websockets` (the image uses `python:3.12-slim-bookworm`).

## Docker build

See [Dockerfiles](../operations/dockerfiles.md).

```bash
# from the repository root
docker compose --profile demo build consumer                  # -> hub-consumer:latest
docker build -t hub-consumer:latest services/hub-consumer
```

- Base `python:3.12-slim-bookworm`; `pip install -r requirements.txt`; copies `consumer.py` only. Runs as root; no `HEALTHCHECK`. Image size 133 MB (isolated build, 2026-11-01).
- `services/hub-consumer/requirements.txt` is **not yet tracked by Git** (`git status` shows it as untracked, 2026-11-01). Until it is added and committed, a fresh clone cannot build this image.

## Standalone startup

All scenarios: [Startup scenarios](../operations/startup-scenarios.md), [Docker commands](../operations/docker-commands.md).

**With Compose** (from the repository root):

```bash
docker compose --profile demo up -d --build consumer           # consumer + hub (dependency)
docker compose --profile demo up -d --no-deps consumer         # consumer only; the hub already runs in this project
docker compose --profile demo logs -f consumer
docker compose --profile demo stop consumer                    # stop it (the hub keeps running)
```

To run it without saving frames, start the native client below instead, or override `command:` in a local overlay.

**Natively** (from the repository root, against a hub on this machine):

```bash
pip install -r services/hub-consumer/requirements.txt
python services/hub-consumer/consumer.py --url ws://localhost:8765 --all --duration 30
python services/hub-consumer/consumer.py --url ws://localhost:8765 --cameras <camera uid or name> --fps 2 --save-dir /tmp/consumer-frames
```

## Tests and health verification

- No `HEALTHCHECK`. A working consumer logs `connected: ...`, the camera list, `<< {'op': 'subscribed', ...}` and then one line per `--print-every` frames with `lag` and `median`.
- `GET http://localhost:8080/api/consumers` on the hub lists connected WebSocket clients.

| Test | Result (2026-11-01) |
|---|---|
| `tests/smoke/compose-smoke.sh` (isolated, `/captured` on tmpfs) | passed: the consumer receives frames |
| `bash tests/integration/integration_test.sh` (runs `services/hub-consumer/consumer.py --url ws://localhost:8765 --all --duration 6`) | about 180 frames from each of 4 cameras, median lag 2-3 ms |
| Image build | builds (133 MB); it did not build before the move |

## Troubleshooting

| Symptom | Likely cause | What to check / do |
|---|---|---|
| Container keeps restarting; traceback about the connection | hub not up yet, or not reachable as `ws://hub:8765` | `docker compose ps hub`, `docker compose logs hub`. No retry loop in the code; the restart policy retries. |
| `connected: protocol None, ...` | the hub's `welcome` has no `protocol` field (`services/camera-hub/hub_ws.py:ClientSession.run`) | Cosmetic. |
| Only `no data for 30s` | no live camera in the hub | Check `/api/health` (`live`) and add or start cameras. |
| `services/hub-consumer/captured/` grows fast | every frame is saved | Stop the consumer or drop `--save-dir` with a command override. |
| Cannot delete files in `captured/` as a normal user | root-owned files from the container (inferred) | Clean up with care; it is runtime output only. |
| Build fails at `COPY requirements.txt` | `requirements.txt` missing (fresh clone before it was committed) | Add `services/hub-consumer/requirements.txt` to Git. |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md)

## Known limitations

- No reconnection, no backoff: one connection per process.
- `--duration` is checked only after a message arrives (or after the 30 s receive timeout), so it can overrun by up to 30 s (from code).
- Unbounded disk use with `--save-dir`.

## Unverified

- Long-running behaviour (days) beyond the bounded lag statistics.
