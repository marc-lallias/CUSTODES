---
type: flow
status: current
confidence: verified
flow_id: detection-voxels-to-dashboard
---
# Flow: Detection voxels to the dashboard

## Trigger and goal

The detector runs with at least `hit_threshold` cameras streaming. Goal: voxels where several cameras see motion appear live on the dashboard map.

## Sequence

1. **Subscribe.** The [detector](../services/detector.md) connects to the hub (`hub.url` = `HUB_URL`; `ws://hub:8765` in the root `compose.yaml`), sends `list`, then `subscribe` with `cameras` from `hub.cameras` and `payload: "jpeg"`, and pings every `ping_every_s` (10 s) to measure clock offset (`services/detector/detector/hub_client.py:78-143`).
2. **Scene geometry.** Camera poses and scene boxes come from the `list` reply (`on_state(scenes, cameras)` → `service.py:_on_state`, filtered by `hub.scenes`); every `registry_event` triggers an immediate fresh `list` (`hub_client.py:122-129`). The subscription itself is sent once per connection.
3. **Sync.** Frames from different cameras are grouped when within `realtime.sync_tolerance_s` (0.10 s); frames older than `max_frame_age_s` are dropped (`services/detector/config.yaml` `realtime:`).
4. **Detect.** Per-camera motion (`motion.py`) → rays (`raycast.py`) → voxel hits (`voxel_grid.py`, `detect.py`), confirmed after `confirm_ticks`.
5. **Emit.** `outputs/dashboard.py` re-maps voxels onto the dashboard's `cell_m` lattice and emits `voxel_update {"voxels": {"i,j,k": value}}` at up to `max_hz`, plus `detector_info` on change ([Detector → dashboard voxels](../contracts/detector-dashboard-socketio.md)).
6. **Display.** The [dashboard](../services/dashboard.md)'s `handle_voxel_update` updates `detection_store` and, if the `voxels` layer is visible, broadcasts `dynamic_layer` to browsers. New browsers get the current voxels on `connect`.
7. **Shutdown.** `clear_voxels` → dashboard broadcasts `remove_dynamic_layer`.

## Failure and recovery

- Hub reconnect: 1 → 30 s backoff (`config.yaml` `hub.reconnect_*`); `services/detector/README.md` states a hub restart and a pose change are followed.
- Dashboard reconnect: output base class retries 1 s doubling to 30 s (`outputs/base.py:104-134`); ticks above `max_hz` are dropped, not queued.
- Lagging camera: dropped, others stay real time (`services/detector/README.md` "Tests").
- `detector_info` / `detection_update` are silently ignored by the real dashboard (no handler).

## Verification

- Source: `services/detector/detector/hub_client.py`, `service.py`, `outputs/dashboard.py`; `services/dashboard/socket_events.py:126-141`, `voxel_store.py`.
- Demo without real services: from the repository root, `docker compose --profile detector-demo up --build detector-demo` (services `mock-hub`, `mock-dashboard`, `detector-demo` in `compose.yaml`; the stand-in dashboard is published on host port `${MOCK_DASHBOARD_PORT:-5001}`, because 5000 belongs to the real dashboard), or, from `services/detector/`, `python -m tools.demo --seconds 20` (`services/detector/README.md`). The old per-folder `demo` profile of the detector no longer exists; profile `demo` in the root `compose.yaml` now contains only the example consumer (`consumer`).
- Manual producer: `services/dashboard/send_voxels.py`.
- Tests: detector `services/detector/tests/test_integration.py`, `tests/test_outputs.py` (against stand-ins). `tests/smoke/compose-smoke.sh` checks only that `detector` logs `connected to hub` / `output dashboard ready` against the real services, and that `detector-demo` does the same against `ws://mock-hub:8765` / `http://mock-dashboard:5000` (2026-11-01, isolated copy). Voxels reaching a browser were not checked.

## Impact of a change

Changing `CELL_M`/`VOXEL_CELL_M` on the dashboard requires the detector output's `cell_m` to match. Adding a scene id to `voxel_update` requires changes on both sides.
