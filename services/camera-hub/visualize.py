"""
visualize.py
------------
PyVista scene visualiser. Draws the scene cube, cameras, frustums, rays, aim
lines, object paths, voxels, and (optionally) a textured basemap ground plane.
"""

from __future__ import annotations
import weakref
import numpy as np

from src.scene import Scene
from src.camera import Camera


# ---- shared colour palette ------------------------------------------------ #
_C_CUBE = "#1f77b4"
_C_FWD = "#d62728"
_C_UP = "#2ca02c"
_C_RIGHT = "#1f77b4"
_C_FRUST = "#ff7f0e"
_C_PATH = "#e377c2"
_C_RAY = "#7f7f7f"


def _safe_close_plotter(plotter) -> None:
    """
    Close a PyVista plotter, swallowing any error.

    PyVista/VTK mesh objects have a ``__del__`` that, if left to interpreter
    shutdown GC, can run *after* VTK's module globals are torn down --
    printing a harmless but noisy ``Exception ignored in __del__``. Closing
    the plotter deterministically (via a weakref finalizer that runs before
    module teardown, or explicit ``close()`` / ``with``) avoids that.
    """
    try:
        plotter.close()
    except Exception:
        pass


class Visualizer:
    """PyVista / VTK scene visualiser."""

    def __init__(self, scene: Scene, basemap=None, *,
                 off_screen: bool = False, window_size=(960, 800)):
        self.scene = scene
        self.basemap = basemap
        self.off_screen = off_screen
        self._window_size = window_size
        self._finalizer = None
        self.plotter = self._new_plotter()
        self._arm_finalizer()

    # ---------------- plotter lifecycle ---------------- #
    def _arm_finalizer(self):
        if self._finalizer is not None:
            self._finalizer.detach()
        self._finalizer = weakref.finalize(self, _safe_close_plotter, self.plotter)

    def _new_plotter(self):
        import pyvista as pv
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
        self._arm_finalizer()
        return self.plotter

    def soft_reset(self):
        """Soft reset: clear all actors but keep the same plotter."""
        self.plotter.clear()
        self.plotter.set_background("white")
        self.plotter.add_axes(xlabel="X/East", ylabel="Y/North", zlabel="Z/Up")
        return self.plotter

    def reset_camera(self, azimuth=30, elevation=20):
        """Reset view camera to a nice default angle."""
        self.plotter.reset_camera()
        self.plotter.camera.azimuth = azimuth
        self.plotter.camera.elevation = elevation
        return self.plotter

    # ---------------- helpers ---------------- #
    def _axis_len(self, override=None):
        return override if override is not None else self.scene.size * 0.12

    def _add_label(self, point, text):
        self.plotter.add_point_labels([point], [text], font_size=12,
                                      point_size=1, shape=None, always_visible=True)

    # ---------------- basemap ---------------- #
    def add_basemap(self, **mesh_kwargs):
        """Attach the configured basemap (textured ground plane)."""
        if self.basemap is None:
            return None
        return self.basemap.add_base_map(self.plotter, **mesh_kwargs)

    # ---------------- cube ---------------- #
    def plot_cube(self, color=_C_CUBE, opacity=0.10, show_edges=True):
        import pyvista as pv
        lo, hi = self.scene.bounds
        box = pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
        self.plotter.add_mesh(box, color=color, opacity=opacity, show_edges=False)
        if show_edges:
            self.plotter.add_mesh(box.extract_all_edges(), color=color, line_width=2)
        self.plotter.add_mesh(pv.PolyData(self.scene.center.reshape(1, 3)),
                              color=color, point_size=12, render_points_as_spheres=True)
        return self.plotter

    # ---------------- cameras ---------------- #
    def plot_camera(self, camera: Camera, axis_len=None, label=True):
        import pyvista as pv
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
        """Plot one camera's view frustum (4 sides + far plane)."""
        import pyvista as pv
        if camera.distance is None:
            distance = self.scene.size * 0.7
        elif camera.distance is not None:
            distance = camera.distance
        hw = np.tan(np.radians(camera.fov_degrees) * 0.5)
        hh = hw * camera.height / camera.width
        local = np.array([[-hw, -hh, -1], [hw, -hh, -1],
                          [hw, hh, -1], [-hw, hh, -1]], dtype=np.float32) * distance
        far = (camera.R @ local.T).T + camera.position
        pts = np.vstack([camera.position, far])
        faces = np.hstack([[3, 0, 1, 2], [3, 0, 2, 3], [3, 0, 3, 4],
                           [3, 0, 4, 1], [4, 1, 2, 3, 4]])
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

    # ---------------- object path ---------------- #
    def plot_object_path(self, obj_start, obj_end, n=20, color=_C_PATH):
        import pyvista as pv
        ts = np.linspace(0, 1, n)[:, None]
        pts = np.asarray(obj_start) * (1 - ts) + np.asarray(obj_end) * ts
        self.plotter.add_mesh(pv.lines_from_points(pts), color=color, line_width=3)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_start), color="#2ca02c")
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_end), color="#d62728")
        return self.plotter

    # ---------------- voxels ---------------- #
    def plot_voxel_grid(self, origin=None, spacing=None, dims=None,
                        color=_C_CUBE, opacity=0.05):
        import pyvista as pv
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
        import pyvista as pv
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
            # Keep cells STRICTLY above the threshold.
            vmax = float(np.nanmax(values)) if values.size else 0.0
            span = vmax - float(threshold)
            eps = span * 1e-6 if span > 0 else 1e-6
            solid = grid.threshold(float(threshold) + eps, scalars="values")
            if solid.n_cells:
                self.plotter.add_mesh(solid, cmap=cmap, clim=clim,
                                      show_scalar_bar=show_scalar_bar, scalars="values")
        else:
            self.plotter.add_volume(grid, cmap=cmap, opacity=opacity,
                                    clim=clim, scalars="values",
                                    show_scalar_bar=show_scalar_bar)
        return grid

    # ---------------- aim / rays ---------------- #
    def plot_aim_in_cube(self, camera: Camera, color=_C_FWD, line_width=4,
                         show_full_ray=True, mark_hit=True):
        import pyvista as pv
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
        import pyvista as pv
        if length is None:
            length = self.scene.size * 0.9
        o, d = camera.pixel_to_ray(u, v)
        self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, o + d * length])),
                              color=color, line_width=line_width)
        return self.plotter

    def plot_pixel_hit(self, camera: Camera, u, v, world_z,
                       color="yellow", radius=15, label=True):
        """Plot where a specific pixel hits a horizontal plane at ``world_z``."""
        import pyvista as pv
        hit_point = camera.pixel_to_altitude(u, v, world_z)
        if hit_point is None:
            print(f"Pixel ({u}, {v}) does not intersect altitude {world_z}")
            return None
        self.plotter.add_mesh(pv.Sphere(radius=radius, center=hit_point),
                              color=color, opacity=1.0)
        if label:
            self.plotter.add_point_labels([hit_point], [f"Hit @ {world_z:.0f}m"],
                                          font_size=12, always_visible=True)
        return hit_point

    def plot_pixel_cone(self, camera: Camera, u, v, length=800.0,
                        color="#ff7f0e", opacity=0.35, show_edges=True):
        """Plot the real square pyramid (cone) covered by one pixel."""
        import pyvista as pv
        apex, corners = camera.pixel_cone(u, v, length=length)
        pts = np.vstack([apex, corners])
        faces = np.hstack([[3, 0, 1, 2], [3, 0, 2, 3], [3, 0, 3, 4],
                           [3, 0, 4, 1], [4, 1, 2, 3, 4]])
        cone = pv.PolyData(pts, faces)
        self.plotter.add_mesh(cone, color=color, opacity=opacity,
                              show_edges=show_edges, edge_color=color, line_width=2)
        return apex, corners

    def plot_footprint(self, camera: Camera, altitude_m, color="#ff7f0e",
                       opacity=0.3, nu=8, nv=8, show_rays=True):
        import pyvista as pv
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
        import pyvista as pv
        cams = cameras if cameras is not None else self.scene.cameras
        wp = np.asarray(world_point, dtype=np.float32)
        for cam in cams:
            seg = pv.lines_from_points(np.vstack([cam.position, wp]))
            self.plotter.add_mesh(seg, color=color, line_width=line_width)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.008, center=wp), color="yellow")
        return self.plotter

    # ---------------- full scene ---------------- #
    def plot_scene(self, obj_start=None, obj_end=None, with_frustums=True,
                   frustum_distance=None, voxels=None, voxel_threshold=None,
                   reset_camera=True, with_basemap=True):
        """Assemble the full scene: basemap + cube + cameras (+frustums) +
        optional object path + optional voxels."""
        if with_basemap and self.basemap is not None:
            self.add_basemap()
        self.plot_cube()
        self.plot_cameras(with_frustums=with_frustums, frustum_distance=frustum_distance)
        if obj_start is not None and obj_end is not None:
            self.plot_object_path(obj_start, obj_end)
        if voxels is not None:
            self.plot_voxels(voxels, threshold=voxel_threshold)
        if reset_camera:
            self.reset_camera()
        return self.plotter

    # ---------------- 2D projection (matplotlib) ---------------- #
    def plot_projection(self, camera: Camera, world_points, ax=None, connect=False):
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
        ax.set_title(f"Camera {camera.camera_id} image ({len(us)}/{len(pts)} visible)")
        ax.set_xlabel("u (px)"); ax.set_ylabel("v (px)")
        return ax

    @staticmethod
    def save_projection(ax, path):
        ax.figure.savefig(path, dpi=110, bbox_inches="tight")
        return path

    # ---------------- output ---------------- #
    def render(self):
        """Show the interactive window (no-op visual if off_screen=True)."""
        return self.plotter.show()

    def show(self):
        return self.plotter.show()

    def to_html(self, path: str):
        """Export an interactive standalone HTML scene."""
        self.plotter.export_html(path)
        print("exported html:", str(path))
        return path

    def save_image(self, path: str):
        """Save a PNG screenshot (works off-screen and interactive)."""
        self.plotter.render()
        self.plotter.screenshot(path)
        print("saving render:", str(path))
        return path

    save = save_image

    def close(self):
        """Close the VTK plotter and release its resources. Idempotent."""
        if self._finalizer is not None:
            self._finalizer()
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
