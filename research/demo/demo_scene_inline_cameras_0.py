import sys
import numpy as np
import pyvista as pv

from src.scene import Scene
from src.camera import Camera
from src.visualize import Visualizer
import os
os.environ["PYVISTA_OFF_SCREEN"] = "1"
# Build a scene with a camera ring
#scene = Scene.mock(ce

# This creates coords = CoordinateSystem(mode="gps", origin=(47.90, 1.90, 100.0))
gscene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0,0,2000))
print(gscene)

lo, hi = gscene.bounds          # cube corners in world metres

n = 2   # however many you want

for i, x in enumerate(np.linspace(lo[0], hi[0], n)):
    pos_world = np.array([x, lo[1], 0.0], dtype=float)
    raw = gscene.coords.from_world(pos_world)
    gscene.add_camera(raw, azimuth=0, elevation=30, camera_id=i)

# pos_world = np.array([lo[0], lo[1], 0.0], dtype=float)   # (-2000, -2000, 0)
# raw = gscene.coords.from_world(pos_world)
# c1 = gscene.add_camera(raw, azimuth=0, elevation=30, camera_id=0)
# TODO: make the camera being saved in a jsonl so it can be reloaded and visualized in the scene.
# TODO: with a system that check their id


# 3. Plot: cube + camera + aim ray
viz = Visualizer(gscene, off_screen=True)
viz.plot_cube()
for c in gscene.cameras:
    viz.plot_camera(c)
    viz.plot_frustum(c, 4000)
    viz.plot_aim_in_cube(c)    
    u, v = 320, 240
    world_z = 3000
    hit_point = c.pixel_to_altitude(u, v, world_z=5000)  
    apex, corners = c.pixel_cone(u, v, length=500)# 150 meters above sea level      # red ray through the cube = where it aims
    viz.plot_pixel_hit(c, u, v, world_z=world_z, radius=100)
    viz.plot_pixel_cone(c, u, v, length=10000)
viz.save("./pics/inline_all.png")
# viz.show()                        # interactive window

# TODO: faire poper juste avec aim ground relative dans un cube fictif

obj_s = gscene.center + np.array([-300, -200, 100], np.float32)
obj_e = gscene.center + np.array([300, 200, -100], np.float32)
