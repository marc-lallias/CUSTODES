# pyright: reportGeneralTypeIssues=false
"""
visualize.py (PyVista backend)
-------------------------------
Cleaned & improved version.
"""

from __future__ import annotations
import numpy as np
import pyvista as pv

from src.scene import Scene
from src.camera import Camera


_C_CUBE = "#1f77b4"
_C_FWD = "#d62728"
_C_UP = "#2ca02c"
_C_RIGHT = "#1f77b4"
_C_FRUST = "#ff7f0e"
_C_PATH = "#e377c2"
_C_RAY = "#7f7f7f"


class Visualizer:
    def __init__(self, scene: Scene, off_screen: bool = False, window_size=(960, 800)):
        self.scene = scene
        self.off_screen = off_screen
        self._window_size = window_size
        self.plotter = self._new_plotter()

    # ----------------------------------------------------------------- #
    # plotter lifecycle
    # ----------------------------------------------------------------- #
    def _new_plotter(self):
        p = pv.Plotter(off_screen=self.off_screen, window_size=self._window_size)
        p.set_background("white")
        p.add_axes(xlabel="X/East", ylabel="Y/North", zlabel="Z/Up")
        return p

    def reset(self):
        """Hard reset: close current plotter and create a brand new one."""
        try:
            self.plotter.close()
        except Exception:
            pass
        self.plotter = self._new_plotter()
        return self.plotter

    def soft_reset(self):
        """Soft reset: clear all actors but keep the same plotter (faster)."""
        self.plotter.clear()
        self.plotter.set_background("white")
        self.plotter.add_axes(xlabel="X/East", ylabel="Y/North", zlabel="Z/Up")
        return self.plotter

    def reset_camera(self, azimuth=30, elevation=20):
        """Reset camera to a nice default view."""
        self.plotter.reset_camera()
        self.plotter.camera.azimuth = azimuth
        self.plotter.camera.elevation = elevation
        return self.plotter

    def show(self):
        """Show interactive window (does nothing useful if off_screen=True)."""
        return self.plotter.show()

    def save(self, path: str):
        """Save screenshot. Works reliably in both off-screen and interactive mode."""
        self.plotter.render()                    # Important for stability
        self.plotter.screenshot(path)
        print("saving render:", str(path))
        return path

    # ----------------------------------------------------------------- #
    # helpers
    # ----------------------------------------------------------------- #
    def _axis_len(self, override=None):
        return override if override is not None else self.scene.size * 0.12

    def _add_label(self, point, text):
        self.plotter.add_point_labels([point], [text], font_size=12,
                                      point_size=1, shape=None, always_visible=True)

    # ----------------------------------------------------------------- #
    # step plots
    # ----------------------------------------------------------------- #
    def plot_cube(self, color=_C_CUBE, opacity=0.10, show_edges=True):
        lo, hi = self.scene.bounds
        box = pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
        self.plotter.add_mesh(box, color=color, opacity=opacity, show_edges=False)
        if show_edges:
            self.plotter.add_mesh(box.extract_all_edges(), color=color, line_width=2)
        self.plotter.add_mesh(pv.PolyData(self.scene.center.reshape(1, 3)),
                              color=color, point_size=12, render_points_as_spheres=True)
        return self.plotter

    def plot_camera(self, camera: Camera, axis_len=None, label=True):
        L = self._axis_len(axis_len)
        p = camera.position
        self.plotter.add_mesh(pv.Sphere(radius=L * 0.12, center=p), color="black")

        for vec, col in [(camera.forward, _C_FWD),
                         (camera.up, _C_UP),
                         (camera.right, _C_RIGHT)]:
            self.plotter.add_mesh(pv.Arrow(start=p, direction=vec, scale=L), color=col)

        if label:
            self._add_label(p, f"cam{camera.camera_id}")
        return self.plotter

    def plot_frustum(self, camera: Camera, distance=None, color=_C_FRUST, opacity=0.12):
        """
        Plot one camera's view frustum.
        `distance` = how far the frustum extends (in metres).
        """
        if distance is None:
            distance = self.scene.size * 0.6

        hw = np.tan(np.radians(camera.fov_degrees) * 0.5)
        hh = hw * camera.height / camera.width

        # Local corners at z=-1, scaled by distance
        local = np.array([
            [-hw, -hh, -1],
            [ hw, -hh, -1],
            [ hw,  hh, -1],
            [-hw,  hh, -1]
        ], dtype=np.float32) * distance

        far = (camera.R @ local.T).T + camera.position
        apex = camera.position
        pts = np.vstack([apex, far])

        # Proper faces for a frustum (4 sides + far plane)
        faces = np.hstack([
            [3, 0, 1, 2],   # side 1
            [3, 0, 2, 3],   # side 2
            [3, 0, 3, 4],   # side 3
            [3, 0, 4, 1],   # side 4
            [4, 1, 2, 3, 4] # far plane (quad)
        ])

        frustum = pv.PolyData(pts, faces)
        self.plotter.add_mesh(frustum, color=color, opacity=opacity,
                              show_edges=True, edge_color=color)
        return self.plotter

    def plot_cameras(self, with_frustums=False, frustum_distance=None):
        for cam in self.scene.cameras:
            self.plot_camera(cam)
            if with_frustums:
                self.plot_frustum(cam, distance=frustum_distance)
        return self.plotter

    def plot_object_path(self, obj_start, obj_end, n=20, color=_C_PATH):
        ts = np.linspace(0, 1, n)[:, None]
        pts = np.asarray(obj_start) * (1 - ts) + np.asarray(obj_end) * ts
        self.plotter.add_mesh(pv.lines_from_points(pts), color=color, line_width=3)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_start), color="#2ca02c")
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_end), color="#d62728")
        return self.plotter

    # ----------------------------------------------------------------- #
    # voxel plots
    # ----------------------------------------------------------------- #
    def plot_voxel_grid(self, origin=None, spacing=None, dims=None,
                        color=_C_CUBE, opacity=0.05):
        lo, hi = self.scene.bounds
        if dims is None:
            dims = (16, 16, 16)
        nx, ny, nz = dims
        if spacing is None:
            spacing = ((hi[0] - lo[0]) / nx, (hi[1] - lo[1]) / ny, (hi[2] - lo[2]) / nz)
        if origin is None:
            origin = tuple(float(x) for x in lo)

        grid = pv.ImageData(dimensions=(nx + 1, ny + 1, nz + 1),
                            spacing=spacing, origin=origin)
        self.plotter.add_mesh(grid.outline(), color=color, line_width=1)
        self.plotter.add_mesh(grid, style="wireframe", color=color, opacity=opacity)
        return grid

    def plot_voxels(self, values, origin=None, spacing=None,
                    cmap="viridis", opacity="linear", threshold=None,
                    clim=None, show_scalar_bar=True):
        values = np.asarray(values)
        nx, ny, nz = values.shape
        lo, hi = self.scene.bounds
        if spacing is None:
            spacing = ((hi[0] - lo[0]) / nx, (hi[1] - lo[1]) / ny, (hi[2] - lo[2]) / nz)
        if origin is None:
            origin = tuple(float(x) for x in lo)

        grid = pv.ImageData(dimensions=(nx + 1, ny + 1, nz + 1),
                            spacing=spacing, origin=origin)
        grid.cell_data["values"] = values.flatten(order="F")

        if threshold is not None:
            solid = grid.threshold(threshold, scalars="values")
            self.plotter.add_mesh(solid, cmap=cmap, clim=clim,
                                  show_scalar_bar=show_scalar_bar, scalars="values")
        else:
            self.plotter.add_volume(grid, cmap=cmap, opacity=opacity,
                                    clim=clim, scalars="values",
                                    show_scalar_bar=show_scalar_bar)
        return grid

    def plot_aim_in_cube(self, camera: Camera, color=_C_FWD, line_width=4,
                         show_full_ray=True, mark_hit=True):
        info = self.scene.camera_boresight_hit(camera)
        o = camera.position
        if info["enters"]:
            entry, exit_ = info["entry"], info["exit"]
            if show_full_ray:
                self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, entry])),
                                      color=color, line_width=1, opacity=0.5)
            self.plotter.add_mesh(pv.lines_from_points(np.vstack([entry, exit_])),
                                  color=color, line_width=line_width)
            if mark_hit:
                self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=entry), color="yellow")
                self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.009, center=exit_), color=color)
        else:
            self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, info["aim_point"]])),
                                  color=color, line_width=1, opacity=0.5)
        return info

    def plot_pixel_ray(self, camera: Camera, u, v, length=None,
                       color="#d62728", line_width=2):
        if length is None:
            length = self.scene.size * 0.9
        o, d = camera.pixel_to_ray(u, v)
        self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, o + d * length])),
                              color=color, line_width=line_width)
        return self.plotter

    def plot_pixel_hit(self, camera: Camera, u: float, v: float, 
                       world_z: float, color="yellow", radius=15, 
                       label=True):
        """
        Plot where a specific pixel hits a horizontal plane at `world_z`.
        """
        hit_point = camera.pixel_to_altitude(u, v, world_z)
        if hit_point is None:
            print(f"Pixel ({u}, {v}) does not intersect altitude {world_z}")
            return None

        # Visible marker
        self.plotter.add_mesh(
            pv.Sphere(radius=radius, center=hit_point),
            color=color, opacity=1.0
        )

        if label:
            self.plotter.add_point_labels(
                [hit_point], 
                [f"Hit @ {world_z:.0f}m"], 
                font_size=12, always_visible=True
            )
        return hit_point
    
    def plot_pixel_cone(self, camera: Camera, u: float, v: float, 
                        length: float = 800.0, color="#ff7f0e", 
                        opacity=0.35, show_edges=True):
        """
        Plot the real square pyramid (cone) covered by one pixel.
        """
        apex, corners = camera.pixel_cone(u, v, length=length)
        
        pts = np.vstack([apex, corners])
        faces = np.hstack([
            [3, 0, 1, 2], [3, 0, 2, 3], [3, 0, 3, 4], [3, 0, 4, 1],
            [4, 1, 2, 3, 4]
        ])
        
        cone = pv.PolyData(pts, faces)
        self.plotter.add_mesh(cone, 
                              color=color, 
                              opacity=opacity, 
                              show_edges=show_edges, 
                              edge_color=color,
                              line_width=2)
        return apex, corners

    def plot_footprint(self, camera: Camera, altitude_m, color="#ff7f0e",
                       opacity=0.3, nu=8, nv=8, show_rays=True):
        grid = self.scene.camera_footprint(camera, altitude_m, nu=nu, nv=nv)
        if not np.isnan(grid).any():
            surf = pv.StructuredGrid()
            surf.points = grid.reshape(-1, 3)
            surf.dimensions = [nu, nv, 1]
            self.plotter.add_mesh(surf, color=color, opacity=opacity,
                                  show_edges=True, edge_color=color)
        if show_rays:
            o = np.asarray(camera.position, float)
            for (i, j) in [(0, 0), (0, nu - 1), (nv - 1, 0), (nv - 1, nu - 1)]:
                pt = grid[i, j]
                if not np.isnan(pt).any():
                    self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, pt])),
                                          color=color, line_width=1, opacity=0.6)
        return self.plotter

    def plot_rays(self, world_point, cameras=None, color=_C_RAY, line_width=1):
        cams = cameras if cameras is not None else self.scene.cameras
        wp = np.asarray(world_point, dtype=np.float32)
        for cam in cams:
            seg = pv.lines_from_points(np.vstack([cam.position, wp]))
            self.plotter.add_mesh(seg, color=color, line_width=line_width)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.008, center=wp), color="yellow")
        return self.plotter

    # ----------------------------------------------------------------- #
    # full scene
    # ----------------------------------------------------------------- #
    def plot_scene(self, obj_start=None, obj_end=None, with_frustums=True,
                   frustum_distance=None, voxels=None, voxel_threshold=None,
                   reset_camera=True):
        self.plot_cube()
        self.plot_cameras(with_frustums=with_frustums, frustum_distance=frustum_distance)
        if obj_start is not None and obj_end is not None:
            self.plot_object_path(obj_start, obj_end)
        if voxels is not None:
            self.plot_voxels(voxels, threshold=voxel_threshold)
        if reset_camera:
            self.reset_camera()
        return self.plotter

    # ----------------------------------------------------------------- #
    # 2D projection (matplotlib)
    # ----------------------------------------------------------------- #
    def plot_projection(self, camera: Camera, world_points, ax=None, connect=False):
        import matplotlib.pyplot as plt
        if ax is None:
            fig, ax = plt.subplots(figsize=(6, 4.5))
        pts = np.atleast_2d(np.asarray(world_points, dtype=np.float32))
        us, vs = [], []
        for wp in pts:
            px = camera.project(wp)
            if px is not None:
                us.append(px[0])
                vs.append(px[1])
        ax.add_patch(plt.Rectangle((0, 0), camera.width, camera.height,
                                   fill=False, edgecolor="black"))
        if us:
            ax.scatter(us, vs, c=range(len(us)), cmap="plasma", s=25)
            if connect:
                ax.plot(us, vs, color="gray", linewidth=0.8, alpha=0.6)
        ax.set_xlim(0, camera.width)
        ax.set_ylim(camera.height, 0)
        ax.set_aspect("equal")
        ax.set_title(f"Camera {camera.camera_id} image ({len(us)}/{len(pts)} visible)")
        ax.set_xlabel("u (px)")
        ax.set_ylabel("v (px)")
        return ax

    @staticmethod
    def save_projection(ax, path):
        ax.figure.savefig(path, dpi=110, bbox_inches="tight")
        return path
