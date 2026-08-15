"""
demo_scene_inline_cameras.py
----------------------------
A GPS-anchored scene with a line of inline cameras, rendered by PyVista on top
of an OSM basemap. Writes a PNG and an interactive HTML.

Run:
    python demo_scene_inline_cameras.py             # online (downloads OSM tiles)
    OFFLINE=1 python demo_scene_inline_cameras.py   # uses cached local raster
"""

import os
import numpy as np

# Make PyVista happy in headless / CI environments.
# os.environ.setdefault("PYVISTA_OFF_SCREEN", "1")

from src.scene import Scene
from src.map_manager import Basemap
from src.visualize import Visualizer


# --------------------------------------------------------------------- #
#  Visualize settings
# --------------------------------------------------------------------- #
OFFSCREN = False

# --------------------------------------------------------------------- #
#  Switches
# --------------------------------------------------------------------- #
OFFLINE = os.environ.get("OFFLINE", "0") == "1"
GROUND_RASTER = os.environ.get("GROUND_RASTER", "basemap_cache/basemap.png")


# --------------------------------------------------------------------- #
#  1. Build the scene + a line of inline cameras
# --------------------------------------------------------------------- #
scene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000,
                              center_offset=(0, 0, 2000))
print(scene)

lo, hi = scene.bounds          # cube corners in world metres
n = 3                          # however many cameras you want
for i, x in enumerate(np.linspace(lo[0], hi[0], n)):
    pos_world = np.array([x, lo[1], 0.0], dtype=float)
    raw = scene.coords.from_world(pos_world)      # world -> [lat, lon, alt]
    scene.add_camera(raw, azimuth=0, elevation=30, camera_id=i)

print(scene.cameras)


# --------------------------------------------------------------------- #
#  2. Basemap + visualiser -> PNG + HTML
# --------------------------------------------------------------------- #
basemap = Basemap(scene, offline=OFFLINE, raster_path=GROUND_RASTER)

with Visualizer(scene, basemap=basemap, off_screen=False) as viz:
    viz.plot_scene(with_basemap=True, with_frustums=True)
    os.makedirs("pics", exist_ok=True)
    # viz.save_image("pics/demo_scene.png")
    # viz.to_html("pics/demo_scene.html")
    viz.show()

print("Wrote pics/demo_scene.png and pics/demo_scene.html")

