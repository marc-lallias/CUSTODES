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

1. Entry: `hub/web.py:sync_restart` or `hub_ws.py` dispatch `sync_restart` → `CameraRegistry.sync_restart(scene_id)`.
2. Targets: enabled cameras with `kind == "file"`, optionally limited to one scene. Live nodes are left alone.
3. `start_at = time.time() + SYNC_LEAD_S` (`SYNC_LEAD_S = 1.5`, `registry.py:25`). Each source is stopped, rebuilt with `start_at` as a shared barrier, and its paused state is kept.
4. `notify("sync_restart", cameras=ids, start_at=start_at)` → `registry_event` to all WebSocket clients.
5. Reply: `{"restarted": [...], "start_at", "in_s"}`, or `{"restarted": [], "start_at": null, "skipped": "no mp4 cameras"}`.

## Data shape and contracts

- [Hub REST API](../contracts/hub-rest-api.md), [Hub WebSocket API](../contracts/hub-websocket-api.md).
- Frames afterwards carry `ts_source = playback` and `media_pts` ([Camera frame envelope](../contracts/camera-frame-envelope.md)).

## Failure and recovery

- Restart happens under the registry lock. A subscriber's `camera_restarted` rebind logic exists, but whether `sync_restart` triggers rebinding for subscribers is not traced — Unknown.

## Verification

- Source: `camera_service/service/hub/registry.py` (`sync_restart`, ~lines 185–224), `web.py:333-338`.
- README claims about 6 ms agreement across four feeds (not re-measured).
