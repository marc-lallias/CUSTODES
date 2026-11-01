---
type: contract
status: current
confidence: verified
contract_id: hub-websocket-api
---
# Contract: Hub WebSocket API

## Participants and intent

- Producer / owner: [Camera hub](../services/camera-hub.md), `camera_service/service/hub/hub_ws.py` (`HubWebsocketServer`, `ClientSession`).
- Consumers: [Dashboard](../services/dashboard.md) (`dashboard_service/service/hub_client.py`), [Detector](../services/detector.md) (`detector/detection-service/detector/hub_client.py`), [example consumer](../services/hub-consumer-example.md) (`consumer/consumer.py`), the hub's own console (`hub/static/app.js`), detector `tools/mock_hub/` (re-implements the server side).
- Purpose: discover scenes/cameras, subscribe to frame streams, manage scenes/cameras, receive change notifications.

## Transport and discovery

- Protocol: WebSocket (`websockets` library). Control messages are JSON **text**; frames are **binary** (see [Camera frame envelope](camera-frame-envelope.md)). Binary messages from clients are rejected with an `error`.
- Address: `ws://<host>:WS_PORT`, default port 8765, bind `WS_HOST` (default `0.0.0.0`). Consumers configure it via `HUB_WS_URL` (dashboard), `hub.url` / `HUB_URL` (detector), `--url` / `HUB_URL` (consumer).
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
| `subscribe` | `cameras` (list, or `"*"`/omitted = all present and future), `payload` (`"jpeg"` default or `"none"`), `fps` (optional client-side cap) | `{"op":"subscribed","cameras","unknown","unknown_reasons","payload","fps","follow_all"}`, then one `camera_info` per camera, then binary frames |
| `unsubscribe` | `cameras` | `{"op":"unsubscribed","cameras"}` |
| `add_camera` | `scene_id` (optional if only one scene exists), camera fields | `{"op":"ok","action":"add_camera","camera_id","scene_id","camera"}` |
| `remove_camera` | `camera_id` | `{"op":"ok","action":"remove_camera", ...}` |
| `create_scene` | `scene` | `{"op":"ok","action":"create_scene", ...}` |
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
- No server-side retry; clients reconnect on their own: dashboard every `HUB_RECONNECT_S` (default 5 s); detector with backoff `reconnect_min_s`..`reconnect_max_s` (1..30 s in `config.yaml`); hub console starts at 1 s (`static/app.js`).
- Dashboard batches bursts of `registry_event` into one `list` after a settle delay (`hub_client.py:_refresher`).
- Frame back-pressure / drop policy per subscriber: see `Subscription` in `hub_ws.py` (queue from `source.subscribe()`); exact queue size not documented here — Unknown.

## Verification

- Producer: `camera_service/service/hub/hub_ws.py`, `registry.py`.
- Consumers: `dashboard_service/service/hub_client.py:150-190`; `detector/detection-service/detector/hub_client.py:78-143`; `camera_service/service/consumer/consumer.py`.
- Tests: `camera_service/test/test_edge.py` (needs a running hub on `ws://127.0.0.1:8765`); `dashboard_service/service/test/hub_import_test.py`; detector tests run against `tools/mock_hub`.

## Related flows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md)
- [Synchronised mp4 restart](../flows/mp4-sync-restart.md)
- [Camera pose update](../flows/camera-pose-update.md)
