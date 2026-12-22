---
type: runbook
status: current
confidence: inferred
---
# Scenario: simulation (hub + dashboard + detector + skysim)

The real hub, dashboard and detector, with [skysim](../services/skysim.md) providing four simulated sky cameras (ports 6000-6003) and a ground-truth viewer (8090). The mock Pi nodes are left out.

## One scene shared by skysim and the hub

Both services read **`infra/cameras/skysim-scene.json`**:

- skysim, through `SKYSIM_SCENE=/data/cameras/skysim-scene.json` (`compose.yaml`, mount `./infra/cameras:/data/cameras:ro`);
- the hub, which imports every scene file in `/data/cameras` at startup (`SceneStore.import_descriptors`).

The file's camera URLs are `ws://skysim:6000` … `6003`, which the hub container can reach. skysim only uses the port of each URL. No camera has to be added by hand. Format and import rules: [Scene descriptor JSON](../contracts/scene-descriptor-json.md).

## Start

First stop the old `skysim` and old detector containers if they still run ([Running index](README.md#before-the-first-run-old-containers-one-time)). Then:

```bash
HUB_SCENE=simu-11 docker compose --profile sim up -d --build hub dashboard detector skysim
```

- `HUB_SCENE=simu-11` puts that scene on the dashboard map at startup. The live voxels are placed in the box of the scene on the map, so without it ("all scenes") they are drawn in the first hub scene's box, kilometres away. You can also pick it in the dashboard's scene picker, or put `HUB_SCENE=simu-11` in `.env`.
- `--build` matters the first time after a code change: the hub's importer change that reads this file is baked into the image.
- Naming the services leaves out `pi-mock-1`/`pi-mock-2`. To run them as well: `docker compose --profile sim up -d --build`.

## Choose what is simulated

By default skysim renders `services/skysim/config/sim_config.yaml` live. Other **scenarios** are in `services/skysim/config/scenarios/`. Pick one in the list on http://localhost:8090, or at startup:

```bash
SKYSIM_SCENARIO=three-drones HUB_SCENE=simu-11 docker compose --profile sim up -d --build hub dashboard detector skysim
```

`three-drones` and the others there play from a video, which leaves about three CPU cores and 1 GB to the rest of the stack. The first start generates it (about 30 s). All about it, and how to add one: [Simulation scenarios](simulation-scenarios.md).

## Check

```bash
docker compose --profile sim ps                          # skysim and hub should become "healthy"
curl -s localhost:8080/api/scenes                        # a scene named "simu-11"
curl -s localhost:8080/api/cameras                       # NE, NW, SE, SW with ws://skysim:600x
docker compose logs --tail 30 skysim                     # "scene 'simu-11' from /data/cameras/skysim-scene.json: 4 camera(s)"
docker compose logs --tail 30 detector
```

Open http://localhost:8080 (hub), http://localhost:5000 (dashboard), http://localhost:8090 (skysim truth).

## See the detections on the dashboard

- Open http://localhost:5000, make sure the scene on the map is `simu-11` (scene picker, or `HUB_SCENE`) and the **Detections** layer is on. The panel shows the live voxel count.
- **Icons when zoomed out** (toggle under Detections, on by default, remembered per browser): below zoom 14, while there are at most 400 voxels, each group of voxels within 150 m is drawn as one fixed-size reticle icon with its voxel count, coloured by its strongest voxel. Hover shows the count, value and height; click zooms in to the cubes. Settings: `VOXEL_ICON_ZOOM`, `VOXEL_ICON_MAX`, `VOXEL_ICON_CLUSTER_M` on the dashboard ([Dashboard](../services/dashboard.md)).
- Check from a terminal that voxels are being sent: `docker compose logs detector | grep "output dashboard"` should show `showing scene scene_…` for `simu-11`.

## Watch the detector (debug viewer)

The detector has no web page. Its display is a desktop 3-D window, `services/detector/viewer/debug_viewer.py` (PyVista), which runs **on the host**, not in a container:

1. The `detector` container writes snapshots to `services/detector/debug/latest.npz` (bind mount `./services/detector/debug:/app/debug`) while `debug.enabled: true` in `services/detector/config.yaml` (the committed value; at most `max_hz: 2` per second).
2. The viewer follows that folder and redraws when a new snapshot appears.

One-time setup, from the repository root:

```bash
cd services/detector
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-viewer.txt     # numpy + pyvista
```

Then, with the stack running:

```bash
cd services/detector && . .venv/bin/activate
python viewer/debug_viewer.py --dir debug                          # live: follows debug/latest.npz
python viewer/debug_viewer.py --dir debug --show all --hz 2        # every layer, check twice a second
python viewer/debug_viewer.py --dir debug --screenshot out.png --show all --focus   # PNG, no window
```

`services/detector/run-debug.sh` (uncommitted, replaces `run_debug.sh`) runs the same live command, `python viewer/debug_viewer.py --dir debug`. It does not `cd` to its folder, so run it from `services/detector/` with the venv active.

Keys in the window (from the viewer's docstring):

| Key | Shows |
|---|---|
| `y` | rays that reach a voxel another camera supports, coloured by camera |
| `n` | lone rays, in grey |
| `x` | voxels each ray passes through |
| `h` | voxels above threshold, numbered by how many cameras agree |
| `i` | heat map of recent detections |
| `g` | voxel size and tolerance at each detection |
| `z` / `o` | zoom to the strongest detection / back to the whole scene |

Check that snapshots arrive:

```bash
ls -la --time-style=+%H:%M:%S services/detector/debug/          # latest.npz time keeps moving
docker compose logs detector | grep -E "connected to hub|output dashboard ready"
```

If `latest.npz` does not change:

- the detector is not running (`docker compose --profile sim ps`), or
- it receives no frames: the hub has no skysim cameras (see [Troubleshooting](#troubleshooting)), or
- it cannot write the folder: the log says `cannot write to /app/debug`. The container runs as uid 10001 (see [Detector](../services/detector.md)).

Needs a machine with a display. Verified from code (`viewer/debug_viewer.py` argparse and docstring, `run-debug.sh`, `config.yaml` `debug:`); the viewer was **not** opened in this pass.

## Change the scene

1. Edit `infra/cameras/skysim-scene.json` (or replace it with a new `GET /api/scenes/<id>/export`, with URLs `ws://skysim:<port>`).
2. Restart skysim: `docker compose --profile sim restart skysim`.
3. The hub imports each **file name** once, so it does not pick up the edit by itself. Delete the old scene in the hub console (or `curl -X DELETE localhost:8080/api/scenes/<scene_id>`), then press "Import descriptors" (`curl -X POST localhost:8080/api/scenes/import`).

The videos of recorded scenarios follow: at its next start, skysim generates again those made with another scene.

What flies and how the images look is not in the scene but in the [scenario](simulation-scenarios.md). In live mode, saving `services/skysim/config/sim_config.yaml` or the scenario file applies the `objects` and `image` settings without a restart.

## Things to know

- If the hub state already had this scene (same `scene_id`), the import creates a **second copy** with a new id instead of replacing it. Delete the one you do not want.
- The hub imports the file even without the `sim` profile. Its four cameras then stay "reconnecting". That is harmless.
- A scene with ports other than 6000-6003 needs matching `ports:` in `compose.yaml`.
- Running natively on the host instead? Use `services/skysim/scenes/scene-1.json` (`ws://127.0.0.1:600x`), see [Hybrid](hybrid-native.md).

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| The hub has no `simu-11` scene after a restart | The scene was deleted after its first import. The hub imports each file name **once** (recorded in its state) and never recreates a deleted scene at startup (`SceneStore.import_descriptors(force=False)`) | Hub console "Import descriptors", or `curl -s -X POST localhost:8080/api/scenes/import` (`force=True` re-imports files whose scene is gone). No restart needed |
| A camera URL reads `ws://ws:127.0.0.1:5502` | It was typed as `ws:127.0.0.1:5502` (no `//`). `normalise_url` (`services/camera-hub/store.py`) only recognises `ws://`, `wss://`, `http://`, `https://` and prefixes anything else with `ws://` | Use `ws://skysim:600x`, e.g. `curl -X PATCH localhost:8080/api/cameras/<camera_id> -H 'Content-Type: application/json' -d '{"url":"ws://skysim:6000"}'` |
| Cameras "reconnecting" with `ws://127.0.0.1:…` | Inside the hub container, `127.0.0.1` is the hub itself | Use `ws://skysim:<port>` |
| An older scene (for example from before the reorganization) is shown instead of `simu-11` | It comes from the hub's persistent volume `camera-hub_hub-state`; its camera poses differ from what skysim renders | Use `simu-11`, or export the scene you want into `skysim-scene.json` (see [Change the scene](#change-the-scene)) |
| Detections panel counts voxels but they are far from the cameras | The dashboard map shows another scene or "all scenes" | Pick `simu-11` in the scene picker, or start with `HUB_SCENE=simu-11` |
| No detector snapshots / nothing on the dashboard | No frames reach the detector | See [Watch the detector](#watch-the-detector-debug-viewer) |

## Stop

```bash
docker compose --profile sim stop                        # or: down (never -v)
```

## Verification

- On 2026-11-25, outside Compose: the hub's importer (in the `custodes-isolated/camera-hub` image) imported `simu-11` with its four cameras, and skysim's `load_scene` served the same four on 6000-6003. Covered by `services/camera-hub/tests/test_import.py`.
- `docker compose config -q` passes for `compose.yaml` and the isolated overlay.
- The full stack in this scenario was **not** started.

Related: [Running index](README.md) · [Simulation scenarios](simulation-scenarios.md) · [skysim](../services/skysim.md) · [Camera hub](../services/camera-hub.md)
