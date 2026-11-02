---
type: contract
status: current
confidence: verified
contract_id: hub-websocket-api
---
# Contract: Hub WebSocket API

## Participants and intent

- Producer / owner: [Camera hub](../services/camera-hub.md), `services/camera-hub/hub_ws.py` (`HubWebsocketServer`, `ClientSession`).
- Consumers: [Dashboard](../services/dashboard.md) (`services/dashboard/hub_client.py`), [Detector](../services/detector.md) (`services/detector/detector/hub_client.py`), [example consumer](../services/hub-consumer-example.md) (`services/hub-consumer/consumer.py`), the hub's own console (`services/camera-hub/static/app.js`), detector `services/detector/tools/mock_hub/` (re-implements the server side).
- Purpose: discover scenes/cameras, subscribe to frame streams, manage scenes/cameras, receive change notifications.

## Transport and discovery

- Protocol: WebSocket (`websockets` library). Control messages are JSON **text**; frames are **binary** (see [Camera frame envelope](camera-frame-envelope.md)). Binary messages from clients are rejected with an `error`.
- Address: `ws://<host>:WS_PORT`, default port 8765, bind `WS_HOST` (default `0.0.0.0`). Consumers configure it via `HUB_WS_URL` (dashboard), `hub.url` / `HUB_URL` (detector), `--url` / `HUB_URL` (consumer). Code defaults are `ws://localhost:8765` (`services/dashboard/config.py:71`, `services/detector/config.yaml:95`, `services/hub-consumer/consumer.py:144`); in the root `compose.yaml` all three are set to `ws://hub:8765` (the hub's service name on the `custodes` project network), and the host publishes port 8765.
- Version: no version field. The `welcome` message lists supported `ops`.
- Authentication: none in code.

## Request messages (client → hub)

Verified in `ClientSession.dispatch` (`hub_ws.py:199-278`):

| `op` | Fields | Reply |
|---|---|---|
| `ping` | `t` | `{"op":"pong","t","server_time"}` |
| `list` | — | `{"op":"cameras","cameras":[...],"scenes":[...]}` |
| `list_scenes` | — | `{"op":"scenes","scenes":[...]}` |
| `describe` | `camera_id` (uid or label) | `{"op":"camera_info", ...}` |
| `describe_scene` | `scene_id` | `{"op":"scene_info","scene_id","scene","descriptor"}` |
| `subscribe` | `cameras` (list, or `"*"`/omitted = all present and future), `payload` (`"jpeg"` default or `"none"`), `fps` (optional client-side cap) | `{"op":"subscribed","cameras","unknown","unknown_reasons","payload","fps","follow_all"}`; each subscription task also sends `{"op":"camera_info","camera_id","name","scene_id","scene","camera"}` before its first frame (`Subscription._pump`). The relative order of `subscribed` and `camera_info` is not guaranteed (separate asyncio tasks) |
| `unsubscribe` | `cameras` | `{"op":"unsubscribed","cameras"}` |
| `add_camera` | `scene_id` (optional if only one scene exists), camera fields | `{"op":"ok","action":"add_camera","camera_id","scene_id","camera"}` |
| `remove_camera` | `camera_id` | `{"op":"ok","action":"remove_camera", ...}` |
| `create_scene` | `scene` object (or the scene fields at top level: `store.create_scene(data.get("scene") or data)`) | `{"op":"ok","action":"create_scene", ...}` |
| `remove_scene` | `scene_id` | `{"op":"ok","action":"remove_scene", ...}` |
| `sync_restart` | optional `scene_id` | `{"op":"ok","action":"sync_restart","restarted","start_at","in_s"}` |
| `rescan` | — | `{"op":"ok","action":"rescan","result"}` |

Cameras may be named by `uid` (e.g. `cam_…`) or label; an ambiguous label is refused (`ClientSession._resolve`).

## Server-initiated messages

- On connect: `{"op":"welcome","server_time","client_id","cameras":[uids],"camera_names":{uid: label},"scenes":[scene_ids],"ops":[...]}` (`ClientSession.run`).
- Change notifications, sent to every client: `{"op":"registry_event","event":<name>,"ts", ...payload}` (`registry.py:notify`). Event names verified in code: `camera_added`, `camera_removed`, `camera_updated`, `camera_moved`, `camera_pose`, `camera_restarted`, `paused`, `resumed`, `sync_restart`, `scene_added`, `scene_updated`, `scene_removed`, `scenes_imported`. The module docstring still lists older names `added`/`removed`/`updated`; `on_registry_event` accepts both spellings.
- Subscription side effects: `camera_removed` stops that subscription; `camera_added` auto-subscribes a `follow_all` client; `camera_restarted` rebinds it.

## Errors and lifecycle

- Error shape: `{"op":"error","message":<text>, "request":<op>}`; `request` is present for failed ops (`ClientSession.error`). Unknown op → `unknown op '<op>'`.
- No server-side retry; clients reconnect on their own: dashboard every `HUB_RECONNECT_S` (default 5 s); detector with backoff `reconnect_min_s`..`reconnect_max_s` (1..30 s in `config.yaml`); hub console retries from 1 s doubling to 15 s (`static/app.js:connectWs`). The detector sends `list` immediately on every `registry_event` (`services/detector/detector/hub_client.py:125-129`).
- Dashboard batches bursts of `registry_event` into one `list` after a settle delay (`hub_client.py:_refresher`).
- Frame back-pressure: each subscription reads its own queue from `FrameSource.subscribe()`, `maxsize = max_queue` (default 4); when full the **oldest frame is dropped** (`services/camera-hub/sources/base.py:90,136,163`). The client `fps` cap skips frames in `Subscription._pump`.
- Event back-pressure: each client's `registry_event` queue holds 64 messages; on overflow **new events are silently dropped** (`registry.py:watch`/`notify`, lines 48–63).
- Subscriptions are bound to a specific source object. `camera_restarted` triggers a rebind; `sync_restart` does **not** emit `camera_restarted`, so existing subscriptions to mp4 cameras appear to stay bound to the stopped sources — inferred from code, not executed (see [Synchronised mp4 restart](../flows/mp4-sync-restart.md)).

## Verification

- Producer: `services/camera-hub/hub_ws.py`, `registry.py`.
- Consumers: `services/dashboard/hub_client.py:150-190`; `services/detector/detector/hub_client.py:78-143`; `services/hub-consumer/consumer.py`.
- Tests: `services/camera-hub/tests/test_edge.py` (starts its own hub from `services/camera-hub/` and connects to `ws://127.0.0.1:8765`, so that port must be free; on 2026-11-01 13 of 19 checks passed, the 6 failures expect cameras `camera_1`/`camera_3` that `infra/cameras/cameras.json` does not define); `services/dashboard/test/hub_import_test.py`; detector tests run against `services/detector/tools/mock_hub`, whose `hub_ws.py` is pinned by SHA-256 in `services/detector/tests/test_integration.py:24,34` and is currently byte-identical to the hub's (re-checked 2026-11-01, see [code copies](../architecture/code-copies.md)).
- Compose wiring: `tests/smoke/compose-smoke.sh` checks that the detector connects to `ws://hub:8765`, that the dashboard's `GET /api/hub` reports `connected`, and that the consumer (profile `demo`) receives frames (27/27 checks passed on 2026-11-01, isolated copy).

## Related flows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update](../flows/camera-pose-update.md)
