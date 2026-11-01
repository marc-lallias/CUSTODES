---
type: contract
status: current
confidence: verified
contract_id: detector-dashboard-socketio
---
# Contract: Detector → dashboard voxels (Socket.IO)

## Participants and intent

- Producer: [Detector](../services/detector.md), `detector/detection-service/detector/outputs/dashboard.py` (`@register("dashboard", "socketio")`, `socketio.AsyncClient`). Also the manual script `dashboard_service/service/send_voxels.py`.
- Consumer: [Dashboard](../services/dashboard.md), `dashboard_service/service/socket_events.py` (`handle_voxel_update`, `clear_voxels` handler) → `voxel_store.py`. Detector stand-in: `tools/mock_dashboard.py`.
- Purpose: show live detection voxels on the dashboard map.

## Transport and discovery

- Socket.IO (python-socketio client → Flask-SocketIO server), default namespace.
- URL: detector `outputs[].url` in `config.yaml`, default `${DASHBOARD_URL:-http://localhost:5000}`; compose sets `DASHBOARD_URL` (default `http://dashboard:5000`). Optional `socketio_path`, `transports`, `namespaces` options pass through to `connect`.
- Authentication: none.

## Events

Event names from `DEFAULT_EVENTS` (`outputs/dashboard.py:46-51`); the detector config can rename them.

| Event | Payload | Dashboard handler |
|---|---|---|
| `voxel_update` | `{"voxels": {"i,j,k": value}}`, value 0..1 | **yes** — `socket_events.py:126` |
| `clear_voxels` | none | **yes** — `socket_events.py:137`, broadcasts `remove_dynamic_layer` |
| `detector_info` | grid info without `descriptor` (voxel size, tolerance, thresholds) | **no handler** |
| `detection_update` | `{"scene_id","ts","detections":[...]}` | **no handler** |

Committed `config.yaml` enables `channels: [voxels, info]`; `detections` is opt-in.

### Voxel key semantics

- `(i, j, k)` index a lattice of cubes of edge `CELL_M` (10.0 m, `dashboard_service/service/voxel_grid.py`) starting at the scene box's minimum corner, in local metres (x=east, y=north, z=up).
- The detector re-maps its own `voxel_size` onto the dashboard lattice; its output `cell_m` must equal the dashboard's `CELL_M` (`outputs/dashboard.py` docstring; `VOXEL_CELL_M` env on the dashboard).
- No scene id is carried: the dashboard shows one scene, so the detector output's `scene` option selects which scene to send.

## Lifecycle

- Rate: `max_hz` (10) and `max_voxels` (4000, strongest first) in `config.yaml`.
- Reconnection is handled by the sink base class (`reconnection=False` on the client; `outputs/base.py`).
- `detector_info` is sent once per connection and when the grid changes (`_info`).
- `clear_on_exit: true` → `clear_voxels` on a clean shutdown.
- Dashboard: `VOXEL_RESET_AFTER` (default 3 s, `config.py`) — stale-voxel reset; exact behaviour in `voxel_store.py` not traced here.

## Verification

- Producer: `detector/outputs/dashboard.py`; `dashboard_service/service/send_voxels.py`.
- Consumer: `dashboard_service/service/socket_events.py:126-141`.
- Tests: detector `tests/test_outputs.py`, `tests/test_integration.py` (against `tools/mock_dashboard.py`, not the real dashboard).

## Related flows

- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
