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
- A near-identical client also exists at `camera_service/service/hub/consumer.py`.

## Runtime

- Listens on nothing.
- Volume: `./captured:/captured` (written: frames land in `captured/<camera_id>/<epoch>.jpg` per the camera README).

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| Out (client) | [Camera hub](camera-hub.md) | [Hub WebSocket API](../contracts/hub-websocket-api.md), [frame envelope](../contracts/camera-frame-envelope.md) | `consumer.py` |

## Testing and change impact

- The detector's tests run `consumer.py` against the detector's simulated hub (detector README, "Tests").

## Unknowns / evidence

- **Likely build break:** the Dockerfile does `COPY requirements.txt .`, but `camera_service/service/consumer/` contains only `consumer.py` and `Dockerfile`. `docker compose --profile demo up` would fail at build — inferred from the file listing, not executed.
