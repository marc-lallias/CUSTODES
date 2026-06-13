"""
visualize.py  (PyVista backend)
-------------------------------
The Visualizer class, rendered with PyVista / VTK instead of matplotlib.

Same public method names as before so it is a drop-in swap:
    plot_cube, plot_camera, plot_frustum, plot_cameras,
    plot_object_path, plot_scene, plot_projection

PyVista-specific upgrades:
  * true depth-correct rendering of cube + frustums + voxels
  * smooth interactive orbit/zoom (.show())
  * plot_voxels / plot_voxel_grid for the voxel region this pipeline targets
  * plot_rays to draw camera->object rays through the volume

Rendering model
---------------
Every plot_* method adds actors to a shared self.plotter and returns that
plotter, so steps compose. Call:
    viz.show()                      -> interactive window
    viz.save("scene.png")           -> off-screen screenshot
    viz.reset()                     -> clear actors, start a new figure

2D image-plane projection (plot_projection) still uses matplotlib, since it is
a flat pixel plot, not a 3D scene.
"""

from __future__ import annotations
import numpy as np
import pyvista as pv

from scene import Scene
from camera import Camera

_C_CUBE   = "#1f77b4"
_C_FWD    = "#d62728"
_C_UP     = "#2ca02c"
_C_RIGHT  = "#1f77b4"
_C_FRUST  = "#ff7f0e"
_C_PATH   = "#e377c2"
_C_RAY    = "#7f7f7f"


class Visualizer:
    def __init__(self, scene: Scene, off_screen: bool = False,
                 window_size=(960, 800)):
        self.scene = scene
        self.off_screen = off_screen
        self._window_size = window_size
        self.plotter = self._new_plotter()

    # ----------------------------------------------------------------- #
    #  plotter lifecycle
    # ----------------------------------------------------------------- #
    def _new_plotter(self):
        p = pv.Plotter(off_screen=self.off_screen, window_size=self._window_size)
        p.set_background("white")
        p.add_axes(xlabel="X/E", ylabel="Y/N", zlabel="Z/Up")
        return p

    def reset(self):
        """Clear the scene and start a fresh figure."""
        try:
            self.plotter.close()
        except Exception:
            pass
        self.plotter = self._new_plotter()
        return self.plotter

    def show(self):
        """Open the interactive window (or render off-screen if configured)."""
        self.plotter.show()
        return self.plotter

    def save(self, path: str):
        """Off-screen screenshot to PNG. Works headless."""
        self.plotter.screenshot(path)
        return path

    # ----------------------------------------------------------------- #
    #  helpers
    # ----------------------------------------------------------------- #
    def _axis_len(self, override=None):
        return override if override is not None else self.scene.size * 0.12

    def _add_label(self, point, text):
        self.plotter.add_point_labels([point], [text], font_size=12,
                                      point_size=1, shape=None,
                                      always_visible=True)

    # ----------------------------------------------------------------- #
    #  step plots
    # ----------------------------------------------------------------- #
    def plot_cube(self, color=_C_CUBE, opacity=0.10, show_edges=True):
        """Plot the scene cube volume as a translucent box + wireframe."""
        lo, hi = self.scene.bounds
        box = pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
        self.plotter.add_mesh(box, color=color, opacity=opacity,
                              show_edges=False)
        if show_edges:
            self.plotter.add_mesh(box.extract_all_edges(), color=color,
                                  line_width=2)
        self.plotter.add_mesh(pv.PolyData(self.scene.center.reshape(1, 3)),
                              color=color, point_size=12,
                              render_points_as_spheres=True)
        return self.plotter

    def plot_camera(self, camera: Camera, axis_len=None, label=True):
        """Plot one camera: position sphere + forward/up/right axis arrows."""
        L = self._axis_len(axis_len)
        p = camera.position
        self.plotter.add_mesh(pv.Sphere(radius=L * 0.12, center=p),
                              color="black")
        for vec, col in [(camera.forward, _C_FWD),
                         (camera.up, _C_UP),
                         (camera.right, _C_RIGHT)]:
            self.plotter.add_mesh(
                pv.Arrow(start=p, direction=vec, scale=L), color=col)
        if label:
            self._add_label(p, f"cam{camera.camera_id}")
        return self.plotter

    def plot_frustum(self, camera: Camera, depth=None, color=_C_FRUST,
                     opacity=0.12):
        """Plot one camera's view frustum out to `depth` metres."""
        if depth is None:
            depth = self.scene.size * 0.6
        hw = np.tan(np.radians(camera.fov_degrees) * 0.5)
        hh = hw * camera.height / camera.width
        cam_corners = np.array([[-hw, -hh, -1], [hw, -hh, -1],
                                [hw, hh, -1], [-hw, hh, -1]], dtype=np.float32)
        far = (camera.R @ (cam_corners * depth).T).T + camera.position
        apex = camera.position
        pts = np.vstack([apex, far])
        faces = np.hstack([
            [3, 0, 1, 2], [3, 0, 2, 3], [3, 0, 3, 4], [3, 0, 4, 1],
            [4, 1, 2, 3, 4],
        ])
        frustum = pv.PolyData(pts, faces)
        self.plotter.add_mesh(frustum, color=color, opacity=opacity,
                              show_edges=True, edge_color=color)
        return self.plotter

    def plot_cameras(self, with_frustums=False):
        """Plot all cameras' positions and look directions."""
        for cam in self.scene.cameras:
            self.plot_camera(cam)
            if with_frustums:
                self.plot_frustum(cam)
        return self.plotter

    def plot_object_path(self, obj_start, obj_end, n=20, color=_C_PATH):
        """Plot a straight-line object path with start/end markers."""
        ts = np.linspace(0, 1, n)[:, None]
        pts = np.asarray(obj_start) * (1 - ts) + np.asarray(obj_end) * ts
        self.plotter.add_mesh(pv.lines_from_points(pts), color=color,
                              line_width=3)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012,
                                        center=obj_start), color="#2ca02c")
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012,
                                        center=obj_end), color="#d62728")
        return self.plotter

    # ----------------------------------------------------------------- #
    #  voxel plots (the reason for the PyVista move)
    # ----------------------------------------------------------------- #
    def plot_voxel_grid(self, origin=None, spacing=None, dims=None,
                        color=_C_CUBE, opacity=0.05):
        """
        Draw an empty voxel grid (wireframe) spanning the cube. `dims` is the
        number of voxels per axis (nx, ny, nz). Defaults to 16^3 filling the
        cube. Returns the pv.ImageData grid so you can reuse it.
        """
        lo, hi = self.scene.bounds
        if dims is None:
            dims = (16, 16, 16)
        nx, ny, nz = dims
        if spacing is None:
            spacing = ((hi[0] - lo[0]) / nx,
                       (hi[1] - lo[1]) / ny,
                       (hi[2] - lo[2]) / nz)
        if origin is None:
            origin = tuple(float(x) for x in lo)
        grid = pv.ImageData(dimensions=(nx + 1, ny + 1, nz + 1),
                            spacing=spacing, origin=origin)
        self.plotter.add_mesh(grid.outline(), color=color, line_width=1)
        self.plotter.add_mesh(grid, style="wireframe", color=color,
                              opacity=opacity)
        return grid

    def plot_voxels(self, values, origin=None, spacing=None,
                    cmap="viridis", opacity="linear", threshold=None,
                    clim=None, show_scalar_bar=True):
        """
        Render a filled voxel volume from a 3D numpy array `values`
        (shape nx, ny, nz). Cells map to the cube unless origin/spacing given.

        - threshold set: only voxels with value > threshold drawn as solid cells
        - otherwise: the array is volume-rendered
        Returns the pv.ImageData built from the array.
        """
        values = np.asarray(values)
        nx, ny, nz = values.shape
        lo, hi = self.scene.bounds
        if spacing is None:
            spacing = ((hi[0] - lo[0]) / nx,
                       (hi[1] - lo[1]) / ny,
                       (hi[2] - lo[2]) / nz)
        if origin is None:
            origin = tuple(float(x) for x in lo)
        grid = pv.ImageData(dimensions=(nx + 1, ny + 1, nz + 1),
                            spacing=spacing, origin=origin)
        grid.cell_data["values"] = values.flatten(order="F")
        if threshold is not None:
            solid = grid.threshold(threshold, scalars="values")
            self.plotter.add_mesh(solid, cmap=cmap, clim=clim,
                                  show_scalar_bar=show_scalar_bar,
                                  scalars="values")
        else:
            self.plotter.add_volume(grid, cmap=cmap, opacity=opacity,
                                    clim=clim, scalars="values",
                                    show_scalar_bar=show_scalar_bar)
        return grid

    def plot_aim_in_cube(self, camera: Camera, color=_C_FWD, line_width=4,
                         show_full_ray=True, mark_hit=True):
        """
        Cast the camera's center ray (boresight) and show WHERE IT AIMS INSIDE
        THE CUBE. Draws the in-cube segment thick; optionally the full ray from
        the camera to the entry as a thin dashed-style line. Marks entry (where
        the aim first meets the cube) and exit points.

        Returns the boresight-hit info dict from Scene.camera_boresight_hit.
        """
        info = self.scene.camera_boresight_hit(camera)
        o = camera.position

        if info["enters"]:
            entry, exit_ = info["entry"], info["exit"]
            # thin lead-in ray: camera -> entry
            if show_full_ray:
                self.plotter.add_mesh(
                    pv.lines_from_points(np.vstack([o, entry])),
                    color=color, line_width=1, opacity=0.5)
            # thick segment inside the cube: entry -> exit
            self.plotter.add_mesh(
                pv.lines_from_points(np.vstack([entry, exit_])),
                color=color, line_width=line_width)
            if mark_hit:
                # entry point = where the camera is "aiming" into the volume
                self.plotter.add_mesh(
                    pv.Sphere(radius=self.scene.size * 0.012, center=entry),
                    color="yellow")
                self.plotter.add_mesh(
                    pv.Sphere(radius=self.scene.size * 0.009, center=exit_),
                    color=color)
        else:
            # ray misses the cube; draw it heading off to its default aim point
            self.plotter.add_mesh(
                pv.lines_from_points(np.vstack([o, info["aim_point"]])),
                color=color, line_width=1, opacity=0.5)
        return info

    def plot_aim_ground(self, camera: Camera, length=None, color=_C_FWD):
        """
        Show where a camera aims RELATIVE TO THE GROUND AND NORTH, WITHOUT the
        cube. Draws, anchored at the camera:
          * a North reference arrow (+Y) and an East reference arrow (+X)
          * the camera's ground-projected heading (azimuth)
          * the actual 3D aim direction (shows the pitch/elevation lift)
          * a short vertical "up" stick to read elevation against
        Adds a text label with the azimuth (compass bearing) and elevation.

        This is the ground/north view: ignores the cube entirely.
        """
        if length is None:
            length = self.scene.size * 0.25
        aim = camera.aim_ground_relative()
        p = camera.position
        # ground anchor directly below the camera position (z of camera)
        ground = np.array([p[0], p[1], p[2]], dtype=np.float32)

        # North (+Y) and East (+X) reference arrows, on the ground plane
        self.plotter.add_mesh(pv.Arrow(start=ground, direction=(0, 1, 0),
                                       scale=length), color="#2ca02c")
        self._add_label(ground + np.array([0, length, 0]), "N")
        self.plotter.add_mesh(pv.Arrow(start=ground, direction=(1, 0, 0),
                                       scale=length * 0.7), color="#1f77b4")
        self._add_label(ground + np.array([length * 0.7, 0, 0]), "E")

        # ground-projected heading (azimuth direction), flat on the plane
        if aim["ground_dir"] is not None:
            self.plotter.add_mesh(
                pv.Arrow(start=ground, direction=aim["ground_dir"],
                         scale=length), color="#ff7f0e")

        # actual 3D aim direction (carries the pitch/elevation)
        self.plotter.add_mesh(
            pv.Arrow(start=p, direction=aim["forward"], scale=length),
            color=color)

        # vertical reference stick to read elevation against
        self.plotter.add_mesh(
            pv.lines_from_points(np.vstack([ground,
                                            ground + np.array([0, 0, length])])),
            color="gray", line_width=1)

        self._add_label(
            p + aim["forward"] * length,
            f"az {aim['azimuth_deg']:.0f}deg  el {aim['elevation_deg']:.0f}deg")
        return aim

    def plot_rays(self, world_point, cameras=None, color=_C_RAY,
                  line_width=1):
        """
        Draw rays from each camera to a world point (e.g. the object), which is
        what ray-voxel carving consumes. cameras defaults to all in scene.
        """
        cams = cameras if cameras is not None else self.scene.cameras
        wp = np.asarray(world_point, dtype=np.float32)
        for cam in cams:
            seg = pv.lines_from_points(np.vstack([cam.position, wp]))
            self.plotter.add_mesh(seg, color=color, line_width=line_width)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.008,
                                        center=wp), color="yellow")
        return self.plotter

    # ----------------------------------------------------------------- #
    #  full scene
    # ----------------------------------------------------------------- #
    def plot_scene(self, obj_start=None, obj_end=None, with_frustums=True,
                   voxels=None, voxel_threshold=None, reset_camera=True):
        """
        The whole scene in one 3D view: cube + cameras + optional path + voxels.
        Pass voxels=<3D array> to overlay a voxel volume (e.g. a carving result).
        """
        self.plot_cube()
        self.plot_cameras(with_frustums=with_frustums)
        if obj_start is not None and obj_end is not None:
            self.plot_object_path(obj_start, obj_end)
        if voxels is not None:
            self.plot_voxels(voxels, threshold=voxel_threshold)
        if reset_camera:
            self.plotter.reset_camera()
            self.plotter.camera.azimuth = 30
            self.plotter.camera.elevation = 20
        return self.plotter

    # ----------------------------------------------------------------- #
    #  2D image-plane plot (matplotlib - it's a flat pixel plot)
    # ----------------------------------------------------------------- #
    def plot_projection(self, camera: Camera, world_points, ax=None,
                        connect=False):
        """Plot what `camera` sees: image plane with projected points."""
        import matplotlib.pyplot as plt
        if ax is None:
            fig, ax = plt.subplots(figsize=(6, 4.5))
        pts = np.atleast_2d(np.asarray(world_points, dtype=np.float32))
        us, vs = [], []
        for wp in pts:
            px = camera.project(wp)
            if px is not None:
                us.append(px[0]); vs.append(px[1])
        ax.add_patch(plt.Rectangle((0, 0), camera.width, camera.height,
                                   fill=False, edgecolor="black"))
        if us:
            ax.scatter(us, vs, c=range(len(us)), cmap="plasma", s=25)
            if connect:
                ax.plot(us, vs, color="gray", linewidth=0.8, alpha=0.6)
        ax.set_xlim(0, camera.width)
        ax.set_ylim(camera.height, 0)
        ax.set_aspect("equal")
        ax.set_title(f"Camera {camera.camera_id} image  "
                     f"({len(us)}/{len(pts)} visible)")
        ax.set_xlabel("u (px)"); ax.set_ylabel("v (px)")
        return ax

    @staticmethod
    def save_projection(ax, path):
        ax.figure.savefig(path, dpi=110, bbox_inches="tight")
        return path
