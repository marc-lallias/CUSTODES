---
type: contract
status: current
confidence: verified
contract_id: detector-dashboard-socketio
---
# Contract: Detector → dashboard voxels (Socket.IO)

## Participants and intent

- Producer: [Detector](../services/detector.md), `services/detector/detector/outputs/dashboard.py` (`@register("dashboard", "socketio")`, `socketio.AsyncClient`). Also the manual script `services/dashboard/send_voxels.py`.
- Consumer: [Dashboard](../services/dashboard.md), `services/dashboard/socket_events.py` (`handle_voxel_update`, `clear_voxels` handler) → `voxel_store.py`. Detector stand-in: `services/detector/tools/mock_dashboard.py`.
- Purpose: show live detection voxels on the dashboard map.

## Transport and discovery

- Socket.IO (python-socketio client → Flask-SocketIO server), default namespace.
- URL: detector `outputs[].url` in `services/detector/config.yaml:108`, default `${DASHBOARD_URL:-http://localhost:5000}`; the root `compose.yaml` sets `DASHBOARD_URL` (default `http://dashboard:5000`, the dashboard's service name on the `custodes` network; `http://host.docker.internal:5000` reaches a dashboard running on the Docker host). Profile `detector-demo` points `detector-demo` at the stand-in `http://mock-dashboard:5000`. Optional `socketio_path`, `transports`, `namespaces` options pass through to `connect`.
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

- `(i, j, k)` index a lattice of cubes of edge `CELL_M` (10.0 m, `services/dashboard/voxel_grid.py`) starting at the scene box's minimum corner, in local metres (x=east, y=north, z=up).
- The detector re-maps its own `voxel_size` onto the dashboard lattice; its output `cell_m` must equal the dashboard's `CELL_M` (`outputs/dashboard.py` docstring; `VOXEL_CELL_M` env on the dashboard).
- No scene id is carried: the dashboard shows one scene, so the detector output's `scene` option selects which scene to send.
- **The dashboard places the keys in the box of the scene currently on its map** (`VoxelStore.set_grid`, called from `py_deck_map.py`). With "all scenes" selected, that is the first hub scene. Both sides must therefore agree on the scene: pick it in the dashboard's scene picker or set `HUB_SCENE` on the dashboard. Observed 2026-11-25: with "all scenes", voxels for `simu-11` were drawn about 19 km west, in `North approach`'s box.

## Lifecycle

- Rate: `max_hz` (10) and `max_voxels` (4000, strongest first) in `config.yaml`.
- Reconnection: the Socket.IO client has `reconnection=False`; the sink base class retries from `retry_s` (default 1 s) doubling to 30 s (`outputs/base.py:47,104-134`). Ticks arriving faster than `max_hz` are counted as `dropped`.
- `detector_info` is sent once per connection and when the grid changes (`_info`).
- `clear_on_exit: true` → `clear_voxels` on a clean shutdown.
- Dashboard: `VoxelStore(reset_after=Config.VOXEL_RESET_AFTER)` (default 3 s, `app.py:93-95`); `send_voxels.py` documents that cubes not refreshed within that time fade. Exact fade logic in `voxel_store.py` not traced.

## Verification

- Producer: `services/detector/detector/outputs/dashboard.py`; `services/dashboard/send_voxels.py` (byte-identical copy at `services/detector/tests/send_voxels.py`, re-checked 2026-11-01, see [code copies](../architecture/code-copies.md)).
- Consumer: `services/dashboard/socket_events.py:126-141`.
- Tests: detector `services/detector/tests/test_outputs.py`, `tests/test_integration.py` (against `tools/mock_dashboard.py`, not the real dashboard). Against the real dashboard, `tests/smoke/compose-smoke.sh` only checks that the detector logs `output dashboard ready` (connection to `http://dashboard:5000`); it does not check that voxels are displayed.

## Related flows

- [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md)
