"""
demo_scene_inline_cameras.py
----------------------------
Same scene as before (a GPS-anchored cube with a line of inline cameras), now
rendered through the backend-agnostic map/visualiser system.

Switch backend and offline mode with two flags (env vars or edit below):

    BACKEND = "pyvista"   ->  high-quality 3D, PNG + export_html
    BACKEND = "pydeck"    ->  interactive web map on a Protomaps basemap, to_html

    OFFLINE = True        ->  use local files only
                             (PyVista: a pre-downloaded raster;
                              PyDeck : a local PMTiles file)

Run:
    python demo_scene_inline_cameras.py
    BACKEND=pydeck python demo_scene_inline_cameras.py
    BACKEND=pyvista OFFLINE=1 python demo_scene_inline_cameras.py
"""

import os
import numpy as np

# Make PyVista happy in headless/CI environments (ignored by PyDeck).
os.environ.setdefault("PYVISTA_OFF_SCREEN", "1")

from src.scene import Scene
from src.camera import Camera
from src.map_manager import make_basemap
from src.visualize import make_visualizer, PyVistaVisualizer

# --------------------------------------------------------------------- #
#  Switches
# --------------------------------------------------------------------- #
BACKEND = os.environ.get("BACKEND", "pydeck").lower()     # "pyvista" | "pydeck"
OFFLINE = os.environ.get("OFFLINE", "0") == "1"

# Local assets used when OFFLINE=True (provide your own pre-downloaded files).
GROUND_RASTER = os.environ.get("GROUND_RASTER", "assets/ground.png")     # PyVista
LOCAL_PMTILES = os.environ.get("LOCAL_PMTILES", "assets/area.pmtiles")   # PyDeck
PROTOMAPS_API_KEY = os.environ.get("PROTOMAPS_API_KEY")  # PyDeck online (optional)


# --------------------------------------------------------------------- #
#  1. Build the scene + a line of inline cameras
# --------------------------------------------------------------------- #
gscene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0, 0, 2000))
print(gscene)

lo, hi = gscene.bounds          # cube corners in world metres
n = 2                           # however many cameras you want
for i, x in enumerate(np.linspace(lo[0], hi[0], n)):
    pos_world = np.array([x, lo[1], 0.0], dtype=float)
    raw = gscene.coords.from_world(pos_world)
    gscene.add_camera(raw, azimuth=0, elevation=30, camera_id=i)


# --------------------------------------------------------------------- #
#  2. Pick a basemap matched to the backend (with offline toggle)
# --------------------------------------------------------------------- #
basemap_kwargs = {}
if BACKEND == "pyvista" and OFFLINE:
    basemap_kwargs["raster_path"] = GROUND_RASTER
if BACKEND == "pydeck":
    basemap_kwargs["api_key"] = PROTOMAPS_API_KEY       # None -> keyless fallback
    if OFFLINE:
        basemap_kwargs["pmtiles_path"] = LOCAL_PMTILES

basemap = make_basemap(BACKEND, gscene, offline=OFFLINE, **basemap_kwargs)
print(f"backend={BACKEND}  offline={OFFLINE}  basemap={type(basemap).__name__}")


# --------------------------------------------------------------------- #
#  3. Build the full scene through the unified visualiser interface
# --------------------------------------------------------------------- #
viz_kwargs = {"off_screen": True} if BACKEND == "pyvista" else {}
viz = make_visualizer(BACKEND, gscene, basemap=basemap, **viz_kwargs)

obj_start = gscene.center + np.array([-300, -200, 100], np.float32)
obj_end = gscene.center + np.array([300, 200, -100], np.float32)

# optional voxel payload (random occupancy for the demo)
voxels = (np.random.rand(8, 8, 8) > 0.85).astype(np.float32)

viz.build_scene(with_frustums=True, frustum_distance=4000,
                obj_start=obj_start, obj_end=obj_end,
                voxels=voxels, voxel_threshold=0.0)

# Per-camera detail shared by both backends + round-trip camera JSON.
camera_json_dir = "camera_json"
os.makedirs(camera_json_dir, exist_ok=True)
for c in gscene.cameras:
    viz.add_aim(c)
    viz.add_pixel_ray(c, 320, 240)

    camera_file = os.path.join(camera_json_dir, f"camera_{c.camera_id}.json")
    c.save_to_file(camera_file, gscene.coords)
    Camera.load_from_file(camera_file, gscene.coords)   # reload round-trip check
    print(f"saved + reloaded camera {c.camera_id} -> {camera_file}")

# PyVista-only extras (pixel hit on an altitude shell + the per-pixel cone).
if isinstance(viz, PyVistaVisualizer):
    for c in gscene.cameras:
        viz.plot_pixel_hit(c, 320, 240, world_z=3000, radius=100)
        viz.plot_pixel_cone(c, 320, 240, length=10000)


# --------------------------------------------------------------------- #
#  4. Output
# --------------------------------------------------------------------- #
os.makedirs("html", exist_ok=True)
if BACKEND == "pyvista":
    viz.save_image("pics/inline_all.png")     # PNG screenshot
    viz.to_html("html/inline_all.html")       # interactive 3D HTML (export_html)
else:
    viz.to_html("html/inline_pydeck_all.html")       # interactive web map (deck.to_html)

print("done.")
