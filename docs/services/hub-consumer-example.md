---
type: service
status: current
confidence: verified
service_id: hub-consumer-example
---
# Service: Example hub consumer

## Responsibility

Reference downstream client of the [camera hub](camera-hub.md): connects to the WebSocket API, subscribes, and prints and/or saves timestamped frames. It is a demo, not part of the production path.

## Implementation locations

- Source: `camera_service/service/consumer/consumer.py`.
- CLI: `--url` (env `HUB_URL`, default `ws://localhost:8765`), `--cameras`, `--all`, `--fps`, `--save-dir` (env `SAVE_DIR`), `--duration`, `--print-every`.
- Dockerfile: `camera_service/service/consumer/Dockerfile` (`CMD ["python", "consumer.py", "--all"]`).
- Compose: service `consumer` (container `camera-consumer`), **profile `demo` only**, `depends_on: hub`, `HUB_URL=ws://hub:8765`.
- A related but **different** client exists at `camera_service/service/hub/consumer.py` (`diff` shows they differ); the detector's tests run a byte-identical copy of the hub/ variant (`detector/detection-service/tests/consumer.py`).

## Runtime

- Listens on nothing.
- Volume: `./captured:/captured` (written: frames land in `captured/<camera_id>/<epoch>.jpg` per the camera README).

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md), [frame envelope](../contracts/camera-frame-envelope.md) | `consumer.py` |

## Testing and change impact

- The detector's `tests/test_integration.py` runs `tests/consumer.py` (copy of `hub/consumer.py`, not of this file) against the simulated hub.

## Unknowns / evidence

- **Likely build break:** the Dockerfile does `COPY requirements.txt .`, but `camera_service/service/consumer/` contains only `consumer.py` and `Dockerfile`. `docker compose --profile demo up` would fail at build — inferred from the file listing, not executed.
