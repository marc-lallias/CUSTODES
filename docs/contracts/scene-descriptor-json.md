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
- Readers: hub importer (`CAMERAS_DIR/*.json`, files starting with `_` ignored; in `compose.yaml` `CAMERAS_DIR=/data/cameras`, bind-mounted read-only from `infra/cameras`); [Dashboard](../services/dashboard.md) `services/dashboard/default_load/scene.json` + `cameras.json` via `scene_json_source.py`; [skysim](../services/skysim.md) `services/skysim/scenes/scene-1.json` (image default) or, in `compose.yaml`, `infra/cameras/skysim-scene.json` (`SKYSIM_SCENE`) via `skysim/scene.py`; camera nodes' config file (alternative pose format).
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

Evidence: `services/camera-hub/README.md` "Creating a scene"; `infra/cameras/cameras.json` (`_comment` documents the fields); `services/dashboard/voxel_grid.py` docstring.

## Variants

- **Hub descriptor folder** (`infra/cameras/*.json`, mounted as `/data/cameras`): adds `name`, `colour`, `cameras` list; cameras placed by `gps_camera_position` / `gps` `[lat, lon, alt_m]`, `azimuth` (deg clockwise from north), `elevation` (deg above horizon), `distance` (m). Source: `infra/cameras/cameras.json`.
- **Hub export / `scenes.json` entry** (`Scene.to_dict`, `model.py:478-489`; served by `GET /api/scenes/<id>/export`): descriptor + `scene_id`, `name`, `colour`, `created_at`, `cameras` as an object keyed by uid (`cam_…`). Camera fields from `CameraSpec.to_dict` include `uid`, `camera_id`, `scene_id`, `name`, `kind`, `url`, `video`, `fps`, `quality`, `gps`, `lat`, `lon`, `alt`, `azimuth_deg`, `elevation_deg`, `fov_degrees`, `width`, `height`, `range_m`, `enabled`. `services/skysim/scenes/scene-1.json` has exactly the top-level keys of this shape; skysim reads `cameras` as that object (`skysim/scene.py:169`) and derives each camera's WebSocket port from its `url` (`scene.py:141-146`).
- **Shared skysim/hub scene** (`infra/cameras/skysim-scene.json`, added 2026-11-25): the hub export shape with camera URLs `ws://skysim:600x`. The hub importer (`SceneStore.import_descriptors`, `services/camera-hub/store.py`) accepts it because it now takes `cameras` either as a list or as the export's object keyed by uid (taken in uid order; each `uid` is re-minted by `add_camera`). If the file's `scene_id` already exists in the hub, the import drops it and mints a new id instead of replacing that scene. Import is still once per **file name** (recorded in the hub state): later edits to the file reach skysim on restart, but not the hub, unless the hub's scene is deleted and "Import descriptors" (`POST /api/scenes/import`) is pressed.
- **Node config** (`services/camera-node/pose_mock_*.json`, mounted as `/data/camera.json` by `compose.yaml`): node pose; `gps_camera_position` required by current hub code.

## Verification

- Hub: `services/camera-hub/store.py`, `model.py`.
- Dashboard: `services/dashboard/scene_json_source.py`, `default_load/`.
- skysim: `services/skysim/skysim/scene.py`.
- `archive/scene-1.json` is a byte-identical duplicate of the skysim scene kept with the delivery archives; nothing reads it.
- No schema file or contract test exists.
