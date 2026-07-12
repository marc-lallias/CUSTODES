"""
diagnose_basemap.py
-------------------
Isolate the PyVista basemap from the rest of the scene. It downloads/loads the
raster and renders ONLY the textured ground plane -- no cube, no voxels -- so you
can tell whether the map itself works, independent of anything occluding it.

    python diagnose_basemap.py

Then open pics/basemap_only.png:
  * map visible      -> the basemap works; in the full scene it sits at the cube
                        floor and is seen *through* the transparent cube.
  * blank / error    -> the raster didn't download/load; read the printout below.
"""

import os
os.environ.setdefault("PYVISTA_OFF_SCREEN", "1")

from src.scene import Scene
from src.map_manager import make_basemap

# Match these to your run:
OFFLINE = False
GROUND_RASTER = "assets/ground.png"     # only used when OFFLINE = True

scene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0, 0, 2000))
print("scene world bounds      :", scene.bounds)

kw = {"raster_path": GROUND_RASTER} if OFFLINE else {}
bm = make_basemap("pyvista", scene, offline=OFFLINE, **kw)
print("geographic bounds W,S,E,N:", bm.geographic_bounds())

# 1) raster acquisition (download in online mode, or local file in offline mode)
try:
    path = bm.ensure_raster()
except Exception as e:
    print("RASTER FAILED:", type(e).__name__, e)
    raise SystemExit(1)

exists = os.path.exists(path)
size = os.path.getsize(path) if exists else 0
print(f"raster path             : {path}")
print(f"raster exists / size    : {exists} / {size} bytes")

# 2) render ONLY the textured ground plane
import pyvista as pv

plane, texture = bm.get_map_layer()
p = pv.Plotter(off_screen=True, window_size=(900, 700))
p.add_mesh(plane, texture=texture)
p.add_axes()
p.reset_camera()
os.makedirs("pics", exist_ok=True)
p.screenshot("pics/basemap_only.png")
p.close()
print("wrote pics/basemap_only.png  <- open it; if the map shows here, the basemap works")
