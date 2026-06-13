import sys
sys.path.insert(0, "/home/claude/scene_lib")
import numpy as np
import pyvista as pv
pv.OFF_SCREEN = True

from scene import Scene
from visualize import Visualizer

# Build a scene with a camera ring
scene = Scene.mock(center=(0, 0, 2000), size=4000)
scene.ring_of_cameras(6, radius=1500, z=0.0)
print(scene)

obj_s = scene.center + np.array([-300, -200, 100], np.float32)
obj_e = scene.center + np.array([300, 200, -100], np.float32)

viz = Visualizer(scene, off_screen=True)

# 1. cube alone
viz.reset(); viz.plot_cube()
viz.save("/home/claude/pv_cube.png"); print("cube ok")

# 2. one camera + frustum
viz.reset(); viz.plot_camera(scene.cameras[0]); viz.plot_frustum(scene.cameras[0])
viz.save("/home/claude/pv_cam.png"); print("cam+frustum ok")

# 3. empty voxel grid
viz.reset(); viz.plot_cube(); viz.plot_voxel_grid(dims=(12, 12, 12))
viz.save("/home/claude/pv_grid.png"); print("voxel grid ok")

# 4. full scene with frustums + path + rays
viz.reset()
viz.plot_scene(obj_s, obj_e, with_frustums=True)
viz.plot_rays(0.5 * (obj_s + obj_e))
viz.save("/home/claude/pv_scene.png"); print("full scene ok")

# 5. a synthetic "carved" voxel volume: a fuzzy blob along the object path
nx = ny = nz = 24
vol = np.zeros((nx, ny, nz), dtype=np.float32)
lo, hi = scene.bounds
xs = np.linspace(lo[0], hi[0], nx)
ys = np.linspace(lo[1], hi[1], ny)
zs = np.linspace(lo[2], hi[2], nz)
gx, gy, gz = np.meshgrid(xs, ys, zs, indexing="ij")
for t in np.linspace(0, 1, 12):
    c = obj_s * (1 - t) + obj_e * t
    d2 = (gx - c[0])**2 + (gy - c[1])**2 + (gz - c[2])**2
    vol += np.exp(-d2 / (2 * 250.0**2))
vol /= vol.max()
print("voxel volume occupancy >0.2:", int((vol > 0.2).sum()), "cells")

# 6. threshold (solid cells) render
viz.reset(); viz.plot_cube()
viz.plot_voxels(vol, threshold=0.2)
viz.save("/home/claude/pv_voxels_solid.png"); print("solid voxels ok")

# 7. volume render overlaid on scene
viz.reset()
viz.plot_scene(voxels=vol, voxel_threshold=None, with_frustums=False)
viz.save("/home/claude/pv_voxels_volume.png"); print("volume render ok")

print("\nALL PV OK")
