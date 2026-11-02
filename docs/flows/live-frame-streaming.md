---
type: flow
status: current
confidence: verified
flow_id: live-frame-streaming
---
# Flow: Live frame streaming (node → hub → consumer)

## Trigger and goal

A camera exists in a hub scene (`kind: remote` with a `url`, or `kind: file` with an mp4). Goal: every subscriber receives each frame with a trustworthy real-life timestamp.

## Sequence

1. **Origin.** A [camera node](../services/camera-node.md) (or [skysim](../services/skysim.md)) captures a frame and stamps `ts`. For mp4 cameras, the hub's `FileFrameSource` decodes and paces the file itself (`ts_source = playback`).
2. **Node → hub.** The hub's `RemoteFrameSource` connects as a client, exchanges `hello`, runs `time_sync`, and receives binary frames ([Camera node protocol](../contracts/camera-node-protocol.md)).
3. **Hub processing.** `remote_source.py` sets `recv_ts`, corrects `ts` by the measured offset (`sensor_corrected`) or falls back to `receive`. Frames go to the source's subscriber queues.
4. **Hub → consumer.** A client sends `subscribe` on the [Hub WebSocket API](../contracts/hub-websocket-api.md). It gets `subscribed` and, from each subscription task, a `camera_info` before that camera's first frame (order between the two is not guaranteed). `Subscription` stamps `send_ts` and adds `extra.name`, `extra.scene_id`, `extra.scene`, applies the client `fps` cap, and strips the payload if `payload: "none"`.
5. **Consumers.** The [detector](../services/detector.md) uses JPEG frames for motion detection; the [example consumer](../services/hub-consumer-example.md) prints or saves them; the hub console subscribes with `payload: "none"` for telemetry.

```mermaid
sequenceDiagram
  participant N as Camera node / skysim
  participant H as Camera hub
  participant C as Consumer (detector, consumer.py, console)
  H->>N: connect, hello, time_sync, get_config
  N-->>H: hello, time_sync_reply, config
  N-->>H: binary frame (header + JPEG)
  C->>H: subscribe {cameras, payload, fps}
  H-->>C: subscribed (+ camera_info per camera, any order)
  H-->>C: binary frame (header with corrected ts, send_ts)
```

## Data shape and contracts

- [Camera frame envelope](../contracts/camera-frame-envelope.md)
- [Camera node protocol](../contracts/camera-node-protocol.md)
- [Hub WebSocket API](../contracts/hub-websocket-api.md)

## Failure and recovery

- Node drop: hub reconnects with 1 s → 30 s backoff and re-measures the clock offset (`services/camera-hub/sources/remote_source.py`; tested by `tests/integration/test_reconnect.py`, 12/12 passed on 2026-11-01).
- Absurd device clock: `ts_source = receive`.
- Slow readers: the node keeps a 2-frame per-client queue dropping the oldest (`services/camera-node/pi_camera_node.py:254, 323-332`; `services/skysim/README.md` documents the same); the hub keeps a 4-frame queue per subscriber, also dropping the oldest (`services/camera-hub/sources/base.py:90,163`).
- Consumer drop: subscriptions are per connection and must be re-sent after a reconnect. The dashboard and the detector reconnect on their own (see [Hub WebSocket API](../contracts/hub-websocket-api.md)). The example consumer has no reconnect loop: `run()` in `services/hub-consumer/consumer.py` opens one connection and ends when it closes; under Compose its `restart: unless-stopped` policy would start the container again (inferred, not exercised).

## Verification

- Source: `services/camera-node/pi_camera_node.py`, `services/camera-hub/sources/remote_source.py`, `services/camera-hub/sources/file_source.py`, `services/camera-hub/hub_ws.py` (`Subscription`, `_subscribe`), `services/camera-hub/protocol.py`.
- Manual check, from the repository root against a hub on the host's port 8765: `python services/hub-consumer/consumer.py --url ws://localhost:8765 --all` (`services/camera-hub/README.md`); `services/skysim/tools/hub_probe.py` against a node. Inside Compose the consumer (profile `demo`) uses `ws://hub:8765`.
- Tests: `services/camera-hub/tests/test_edge.py` (13/19 on 2026-11-01; the failures expect cameras `camera_1`/`camera_3` that `infra/cameras/cameras.json` does not define), `tests/integration/test_reconnect.py`, `tests/integration/integration_test.sh` (node + hub + consumer from the new paths). Paths are no longer hard-coded to `/home/claude`. In the Compose stack, `tests/smoke/compose-smoke.sh` checks node `hello` from the hub container, frames from `pi-mock-1` and `skysim` arriving in the hub, and frames reaching the consumer.

## Impact of a change

A new header field touches `services/camera-hub/protocol.py`, the detector's `services/detector/detector/protocol.py`, `services/detector/tools/mock_hub/protocol.py`, `services/camera-node/pi_camera_node.py`, `services/skysim/skysim/node_server.py`, and any consumer parsing headers (see [code copies](../architecture/code-copies.md)).
