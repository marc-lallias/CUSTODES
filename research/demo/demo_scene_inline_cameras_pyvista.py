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
BACKEND = os.environ.get("BACKEND", "pyvista").lower()     # "pyvista" | "pydeck"
OFFLINE = os.environ.get("OFFLINE", "1") == "1"

# Local assets used when OFFLINE=True (provide your own pre-downloaded files).
GROUND_RASTER = os.environ.get("GROUND_RASTER", "basemap_cache/basemap.png")     # PyVista
LOCAL_PMTILES = os.environ.get("LOCAL_PMTILES", "assets/area.pmtiles")   # PyDeck
PROTOMAPS_API_KEY = os.environ.get("PROTOMAPS_API_KEY")  # PyDeck online (optional)


# --------------------------------------------------------------------- #
#  1. Build the scene + a line of inline cameras
# --------------------------------------------------------------------- #
gscene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0, 0, 2000))
print(gscene)

lo, hi = gscene.bounds          # cube corners in world metres
n = 3                           # however many cameras you want
for i, x in enumerate(np.linspace(lo[0], hi[0], n)):
    pos_world = np.array([x, lo[1], 0.0], dtype=float)
    raw = gscene.coords.from_world(pos_world)
    gscene.add_camera(raw, azimuth=0, elevation=30, camera_id=i)

