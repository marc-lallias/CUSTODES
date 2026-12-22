---
type: contract
status: current
confidence: verified
contract_id: camera-frame-envelope
---
# Contract: Camera frame envelope (binary WebSocket frame)

## Participants and intent

- Producers: [Camera node](../services/camera-node.md) and [skysim](../services/skysim.md) (node → hub); [Camera hub](../services/camera-hub.md) (hub → subscribers).
- Consumers: hub `services/camera-hub/sources/remote_source.py`; [Detector](../services/detector.md); [example consumer](../services/hub-consumer-example.md); hub console (headers only); `tools/yolo-viewer/`; `services/skysim/tools/hub_probe.py`.
- Purpose: deliver one image plus its metadata — above all its real-life timestamp — in a single message, so headers and payloads cannot be mismatched when cameras interleave.

## Transport

One WebSocket **binary** message per frame:

```
[4-byte unsigned big-endian header length][UTF-8 JSON header][payload bytes]
```

`services/camera-hub/protocol.py`: `_LEN = struct.Struct(">I")`, `pack_frame`. Same layout documented in `services/camera-node/pi_camera_node.py` and `services/skysim/skysim/node_server.py`.

## Header fields

From `FrameHeader` (`services/camera-hub/protocol.py`). `None` fields are omitted (`to_dict`).

| Field | Type / unit | Meaning |
|---|---|---|
| `camera_id` | str | camera id (hub output: the camera's uid) |
| `seq` | int | frame sequence number |
| `ts` | float, epoch s UTC | real-life frame time |
| `ts_source` | `sensor` \| `sensor_corrected` \| `playback` \| `receive` | how `ts` was obtained |
| `ts_device` | float, optional | device clock before correction |
| `ts_error` | float s, optional | estimated error (half sync RTT, or half frame period for mp4) |
| `media_pts` | float s, optional | position in the source: mp4 (hub, camera node), or the video of a recorded skysim scenario |
| `recv_ts` | float, optional | hub receive time |
| `send_ts` | float, optional | set by hub just before sending to a consumer |
| `width`, `height` | int | image size |
| `format` | str, default `jpeg` | payload format (skysim also supports `png`, `raw`) |
| `payload_bytes` | int | bytes in this message (0 for `payload: "none"`) |
| `frame_bytes` | int | encoded frame size, always set |
| `extra` | object | free-form; the hub adds `name` (camera label), `scene_id`, `scene` (scene name) — `hub_ws.py:Subscription` |

A camera node that plays an mp4, and skysim playing a [recorded scenario](../running/simulation-scenarios.md), also set `extra.loop`: how many times the video has started over. `ts` keeps running from one loop to the next.

The Pi node and skysim additionally send `channels` (`pi_camera_node.py`, `services/skysim/README.md`); `FrameHeader.from_dict` ignores unknown top-level fields.

## Timestamp rules

- `remote_source.py`: device `ts` is corrected by the measured clock offset → `sensor_corrected`; if no offset yet → `sensor`; if the device clock is missing or absurd (`services/camera-hub/README.md`: more than 120 s off) → `receive`, original kept in `ts_device`.
- `file_source.py`: `ts_source = playback`, `ts_error = period/2`, `media_pts` set.

## Errors and lifecycle

- No acknowledgement. Frames are dropped, oldest first, by bounded queues: node per client `maxsize=2` (`pi_camera_node.py:254`), hub per subscriber `max_queue=4` (`services/camera-hub/sources/base.py:90`). skysim documents the same 2-frame policy.
- Compatibility: no version field. Adding header fields is tolerated by `from_dict`.

## Verification

- Definition: `services/camera-hub/protocol.py` (`FrameHeader`, `pack_frame`).
- skysim builds the header of both its modes in `services/skysim/skysim/runtime.py` (`CameraRuntime.next_header`, `pack_frame`); `media_pts` and `extra.loop` are added in `player.py` (`_send`). Both were seen in the hub's frames on 2026-12-21, `extra.loop` counting up through several loops.
- Copies/consumers: `services/detector/detector/protocol.py` (byte-identical to the hub's), `services/detector/tools/mock_hub/protocol.py` (differs), `services/hub-consumer/consumer.py`, `services/camera-node/pi_camera_node.py`, `services/skysim/skysim/node_server.py`. Comparison re-run on 2026-11-01: [code copies](../architecture/code-copies.md).
- Tests: detector `services/detector/tests/test_sync.py`, `tests/test_integration.py`. The detector suite was run on a copy on 2026-11-01 (119 passed, 2 failed, 2 skipped; the 2 failures predate the reorganization and are in `test_config.py` and in a network-guard check of `test_integration.py`, not in the frame format). End-to-end, `tests/smoke/compose-smoke.sh` reads `frame.json` headers (`ts_source` `sensor_corrected`) for remote cameras fed by `pi-mock-1` and `skysim`.

## Related flows

- [Live frame streaming](../flows/live-frame-streaming.md)
