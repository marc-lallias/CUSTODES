---
type: contract
status: current
confidence: inferred
contract_id: scene-descriptor-json
---
# Contract: Scene descriptor JSON (shared file format)

> Confidence is `inferred`: the core fields are verified in several places, but there is no single schema and several variants coexist.

## Participants and intent

- Owner: [Camera hub](../services/camera-hub.md) (`store.py`, `GET /api/scenes/<id>/descriptor`, `GET /api/scenes/<id>/export`).
- Readers: hub importer (`CAMERAS_DIR/*.json`, files starting with `_` ignored); [Dashboard](../services/dashboard.md) `default_load/scene.json` + `cameras.json` via `scene_json_source.py`; [skysim](../services/skysim.md) `scenes/scene-1.json` via `skysim/scene.py`; camera nodes' config file (alternative pose format).
- Purpose: describe a cube of watched space anchored to a GPS origin, and its cameras.

## Core descriptor (verified)

```json
{"center": [0.0, 0.0, 2000.0], "size": 4000.0,
 "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]}}
```

| Field | Meaning |
|---|---|
| `coords.origin` | `[lat, lon, alt]` of the local frame origin; axes x=East, y=North, z=Up, metres |
| `center` | cube centre in that frame |
| `size` | cube edge, metres (hub: cubes only). The dashboard's `voxel_grid.py` also accepts a `[sx, sy, sz]` size |

Evidence: `camera_service/README.md` "Creating a scene"; `camera_service/service/cameras/cameras.json` (`_comment` documents the fields); `dashboard_service/service/voxel_grid.py` docstring.

## Variants

- **Hub descriptor folder** (`cameras/*.json`): adds `name`, `colour`, `cameras` list; cameras placed by `gps_camera_position` / `gps` `[lat, lon, alt_m]`, `azimuth` (deg clockwise from north), `elevation` (deg above horizon), `distance` (m). Source: `cameras/cameras.json`.
- **Hub export / `scenes.json` entry** (`Scene.to_dict`, `model.py:478-489`; served by `GET /api/scenes/<id>/export`): descriptor + `scene_id`, `name`, `colour`, `created_at`, `cameras` as an object keyed by uid (`cam_…`). Camera fields from `CameraSpec.to_dict` include `uid`, `camera_id`, `scene_id`, `name`, `kind`, `url`, `video`, `fps`, `quality`, `gps`, `lat`, `lon`, `alt`, `azimuth_deg`, `elevation_deg`, `fov_degrees`, `width`, `height`, `range_m`, `enabled`. `simulator/skysim/scenes/scene-1.json` has exactly the top-level keys of this shape; skysim reads `cameras` as that object (`skysim/scene.py:169`) and derives each camera's WebSocket port from its `url` (`scene.py:141-146`).
- **Node config** (`pi/pose_mock_*.json`, `/data/camera.json`): node pose; `gps_camera_position` required by current hub code.

## Verification

- Hub: `camera_service/service/hub/store.py`, `model.py`.
- Dashboard: `dashboard_service/service/scene_json_source.py`, `default_load/`.
- skysim: `simulator/skysim/skysim/scene.py`.
- No schema file or contract test exists.
