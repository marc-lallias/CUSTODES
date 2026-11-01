---
type: contract
status: current
confidence: verified
contract_id: camera-frame-envelope
---
# Contract: Camera frame envelope (binary WebSocket frame)

## Participants and intent

- Producers: [Camera node](../services/camera-node.md) and [skysim](../services/skysim.md) (node → hub); [Camera hub](../services/camera-hub.md) (hub → subscribers).
- Consumers: hub `sources/remote_source.py`; [Detector](../services/detector.md); [example consumer](../services/hub-consumer-example.md); hub console (headers only); `yolo-viewer`; `skysim/tools/hub_probe.py`.
- Purpose: deliver one image plus its metadata — above all its real-life timestamp — in a single message, so headers and payloads cannot be mismatched when cameras interleave.

## Transport

One WebSocket **binary** message per frame:

```
[4-byte unsigned big-endian header length][UTF-8 JSON header][payload bytes]
```

`hub/protocol.py`: `_LEN = struct.Struct(">I")`, `pack_frame`. Same layout documented in `pi_camera_node.py` and `skysim/node_server.py`.

## Header fields

From `FrameHeader` (`camera_service/service/hub/protocol.py`). `None` fields are omitted (`to_dict`).

| Field | Type / unit | Meaning |
|---|---|---|
| `camera_id` | str | camera id (hub output: the camera's uid) |
| `seq` | int | frame sequence number |
| `ts` | float, epoch s UTC | real-life frame time |
| `ts_source` | `sensor` \| `sensor_corrected` \| `playback` \| `receive` | how `ts` was obtained |
| `ts_device` | float, optional | device clock before correction |
| `ts_error` | float s, optional | estimated error (half sync RTT, or half frame period for mp4) |
| `media_pts` | float s, optional | position in source mp4 |
| `recv_ts` | float, optional | hub receive time |
| `send_ts` | float, optional | set by hub just before sending to a consumer |
| `width`, `height` | int | image size |
| `format` | str, default `jpeg` | payload format (skysim also supports `png`, `raw`) |
| `payload_bytes` | int | bytes in this message (0 for `payload: "none"`) |
| `frame_bytes` | int | encoded frame size, always set |
| `extra` | object | free-form; the hub adds `name` (camera label), `scene_id`, `scene` (scene name) — `hub_ws.py:Subscription` |

The Pi node and skysim additionally send `channels` (`pi_camera_node.py`, skysim README); `FrameHeader.from_dict` ignores unknown top-level fields.

## Timestamp rules

- `remote_source.py`: device `ts` is corrected by the measured clock offset → `sensor_corrected`; if no offset yet → `sensor`; if the device clock is missing or absurd (README: more than 120 s off) → `receive`, original kept in `ts_device`.
- `file_source.py`: `ts_source = playback`, `ts_error = period/2`, `media_pts` set.

## Errors and lifecycle

- No acknowledgement. Frames are dropped, oldest first, by bounded queues: node per client `maxsize=2` (`pi_camera_node.py:254`), hub per subscriber `max_queue=4` (`hub/sources/base.py:90`). skysim documents the same 2-frame policy.
- Compatibility: no version field. Adding header fields is tolerated by `from_dict`.

## Verification

- Definition: `camera_service/service/hub/protocol.py` (`FrameHeader`, `pack_frame`).
- Copies/consumers: `detector/detection-service/detector/protocol.py` (byte-identical to the hub's), `detector/detection-service/tools/mock_hub/protocol.py` (differs), `consumer/consumer.py`, `pi/pi_camera_node.py`, `simulator/skysim/skysim/node_server.py`.
- Tests: detector `tests/test_sync.py`, `tests/test_integration.py` (not run here).

## Related flows

- [Live frame streaming](../flows/live-frame-streaming.md)
