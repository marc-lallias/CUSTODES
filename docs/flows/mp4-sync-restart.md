---
type: flow
status: current
confidence: verified
flow_id: mp4-sync-restart
---
# Flow: Synchronised mp4 restart

## Trigger and goal

A user presses "Sync mp4 feeds" in the hub console, calls `POST /api/cameras/sync-restart`, or sends `{"op":"sync_restart"}` on the hub WebSocket (optional `scene_id`). Goal: all recorded feeds restart on one shared timeline so they behave like simultaneous cameras.

## Sequence

1. Entry: `services/camera-hub/web.py:sync_restart` or `hub_ws.py` dispatch `sync_restart` → `CameraRegistry.sync_restart(scene_id)`.
2. Targets: enabled cameras with `kind == "file"`, optionally limited to one scene. Live nodes are left alone.
3. `start_at = time.time() + SYNC_LEAD_S` (`SYNC_LEAD_S = 1.5`, `registry.py:25`). Each source is stopped, rebuilt with `start_at` as a shared barrier, and its paused state is kept.
4. `notify("sync_restart", cameras=ids, start_at=start_at)` → `registry_event` to all WebSocket clients.
5. Reply: `{"restarted": [...], "start_at", "in_s"}`, or `{"restarted": [], "start_at": null, "skipped": "no mp4 cameras"}`.

## Data shape and contracts

- [Hub REST API](../contracts/hub-rest-api.md), [Hub WebSocket API](../contracts/hub-websocket-api.md).
- Frames afterwards carry `ts_source = playback` and `media_pts` ([Camera frame envelope](../contracts/camera-frame-envelope.md)).

## Failure and recovery

- Restart happens under the registry lock.
- **Likely gap (inferred from code, not executed):** subscribers are stored per source object (`sources/base.py:subscribe`, `self._subs`). `sync_restart` replaces the source objects but emits only `sync_restart`. `ClientSession.on_registry_event` rebinds a subscription only on `camera_restarted` (`hub_ws.py:on_registry_event`), which the single-camera `restart_camera` emits (`registry.py:155`). Existing WebSocket subscriptions to the restarted mp4 cameras therefore appear to keep waiting on the stopped sources' queues until the client re-subscribes. That would affect the detector, which subscribes once per connection (`services/detector/detector/hub_client.py:91`), and the console telemetry. Tracked in [audit findings](../tasks/documentation-audit-findings.md).

## Verification

- Source: `services/camera-hub/registry.py` (`sync_restart`, ~lines 185–224), `web.py:333-338`.
- `services/camera-hub/README.md` claims about 6 ms agreement across four feeds (not re-measured).
