# pyright: reportGeneralTypeIssues=false
"""
visualize.py
------------
Backend-agnostic scene visualisation.

All scene-drawing logic (cube, cameras, rays, frustums, aim lines, object
paths, voxels) lives here, behind a common interface so the demo can switch
rendering backends with a single flag:

    BaseVisualizer            shared interface + ``build_scene`` template method
      PyVistaVisualizer       high-quality 3D (PyVista / VTK); export_html / screenshot
      PyDeckVisualizer        fast interactive web maps (PyDeck / deck.gl); to_html

    make_visualizer(backend, scene, basemap=...)   factory

Basemaps are supplied by ``map_manager`` (PyVistaMap / PyDeckMap / GeoServerMap)
and attached via ``add_basemap()``. The Visualizer never downloads tiles or
reads rasters itself -- that responsibility belongs to the basemap provider.

Backward compatibility: ``Visualizer`` is an alias for ``PyVistaVisualizer`` and
keeps every original ``plot_*`` method, so existing scripts keep working.

numpy is required to import this module. pyvista / pydeck / matplotlib are
imported lazily inside the backend that needs them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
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


def _hex_to_rgb(h: str) -> list[int]:
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _safe_close_plotter(plotter) -> None:
    """
    Close a PyVista plotter, swallowing any error.

    PyVista/VTK mesh objects have a ``__del__`` that, if left to the interpreter
    shutdown GC, can run *after* the VTK module globals are torn down -- printing
    a harmless but noisy ``Exception ignored in __del__: 'NoneType' object is not
    callable``. Closing the plotter deterministically (via a weakref finalizer
    that runs before module teardown, or an explicit ``close()`` / ``with``)
    releases those resources while VTK is still alive, so the noise never appears.
    """
    try:
        plotter.close()
    except Exception:
        pass


# ===================================================================== #
#  Base interface
# ===================================================================== #
class BaseVisualizer(ABC):
    """
    Common interface every backend implements, plus a ``build_scene`` template
    method that assembles a full scene using only the abstract primitives -- so
    the high-level "draw everything" flow is written once and shared.
    """

    def __init__(self, scene: Scene, basemap=None):
        self.scene = scene
        self.basemap = basemap

    # -- primitives (implemented per backend) ------------------------------ #
    @abstractmethod
    def add_basemap(self): ...
    @abstractmethod
    def add_cube(self): ...
    @abstractmethod
    def add_camera(self, camera: Camera, **kwargs): ...
    @abstractmethod
    def add_cameras(self, with_frustums: bool = False, frustum_distance=None): ...
    @abstractmethod
    def add_frustum(self, camera: Camera, distance=None): ...
    @abstractmethod
    def add_pixel_ray(self, camera: Camera, u, v, length=None): ...
    @abstractmethod
    def add_aim(self, camera: Camera): ...
    @abstractmethod
    def add_object_path(self, obj_start, obj_end): ...
    @abstractmethod
    def add_rays(self, world_point, cameras=None): ...
    @abstractmethod
    def add_voxels(self, values, threshold=None): ...

    # -- output (implemented per backend) ---------------------------------- #
    @abstractmethod
    def render(self): ...
    @abstractmethod
    def to_html(self, path: str): ...
    @abstractmethod
    def save_image(self, path: str): ...

    # -- shared high-level workflow ---------------------------------------- #
    def build_scene(self, *, with_basemap: bool = True, with_frustums: bool = True,
                    frustum_distance=None, obj_start=None, obj_end=None,
                    voxels=None, voxel_threshold=0.0):
        """
        Assemble a full scene: basemap + cube + cameras (+frustums) + optional
        object path + optional voxels. Identical flow for every backend.

        ``voxel_threshold`` defaults to 0.0 and means "draw cells strictly above
        this value" on both backends -- so an occupancy grid shows only its
        filled cells, not a solid block.
        """
        if with_basemap and self.basemap is not None:
            self.add_basemap()
        self.add_cube()
        self.add_cameras(with_frustums=with_frustums, frustum_distance=frustum_distance)
        if obj_start is not None and obj_end is not None:
            self.add_object_path(obj_start, obj_end)
        if voxels is not None:
            self.add_voxels(voxels, threshold=voxel_threshold)
        return self

    # -- resource cleanup -------------------------------------------------- #
    def close(self):
        """
        Release any backend resources. No-op by default; backends that hold
        native resources (PyVista's VTK plotter) override this. Safe to call
        more than once.
        """
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ===================================================================== #
#  PyVista backend
# ===================================================================== #
class PyVistaVisualizer(BaseVisualizer):
    """
    PyVista / VTK backend. Retains every original ``plot_*`` method (so old code
    keeps working) and implements the unified ``BaseVisualizer`` interface on top.
    """

    def __init__(self, scene: Scene, basemap=None, *,
                 off_screen: bool = False, window_size=(960, 800)):
        super().__init__(scene, basemap=basemap)
        self.off_screen = off_screen
        self._window_size = window_size
        self._finalizer = None
        self.plotter = self._new_plotter()
        self._arm_finalizer()

    def _arm_finalizer(self):
        """
        Bind a weakref finalizer to the current plotter so it is closed before
        interpreter shutdown (avoiding the noisy 'Exception ignored in __del__'
        from PyVista/VTK). Re-armed after ``reset()`` swaps the plotter.
        """
        if self._finalizer is not None:
            self._finalizer.detach()
        self._finalizer = weakref.finalize(self, _safe_close_plotter, self.plotter)

    # ---------------- plotter lifecycle ---------------- #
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
        """Soft reset: clear all actors but keep the same plotter (faster)."""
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
        """Attach the configured PyVista basemap (textured ground plane)."""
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

    add_cube = plot_cube  # unified-interface alias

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

    add_camera = plot_camera  # unified-interface alias

    def plot_frustum(self, camera: Camera, distance=None, color=_C_FRUST, opacity=0.12):
        """Plot one camera's view frustum (4 sides + far plane)."""
        import pyvista as pv
        if distance is None:
            distance = self.scene.size * 0.6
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

    add_frustum = plot_frustum  # unified-interface alias

    def plot_cameras(self, with_frustums=False, frustum_distance=None):
        for cam in self.scene.cameras:
            self.plot_camera(cam)
            if with_frustums:
                self.plot_frustum(cam, distance=frustum_distance)
        return self.plotter

    add_cameras = plot_cameras  # unified-interface alias

    # ---------------- object path ---------------- #
    def plot_object_path(self, obj_start, obj_end, n=20, color=_C_PATH):
        import pyvista as pv
        ts = np.linspace(0, 1, n)[:, None]
        pts = np.asarray(obj_start) * (1 - ts) + np.asarray(obj_end) * ts
        self.plotter.add_mesh(pv.lines_from_points(pts), color=color, line_width=3)
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_start), color="#2ca02c")
        self.plotter.add_mesh(pv.Sphere(radius=self.scene.size * 0.012, center=obj_end), color="#d62728")
        return self.plotter

    add_object_path = plot_object_path  # unified-interface alias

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
            # Keep cells STRICTLY above the threshold, matching the PyDeck
            # backend. PyVista's threshold() is *inclusive* (keeps value >= thr),
            # so an occupancy grid with threshold=0 would keep every empty cell
            # too and render as a solid block -- nudge just above thr to drop them.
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

    add_voxels = plot_voxels  # unified-interface alias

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

    add_aim = plot_aim_in_cube  # unified-interface alias

    def plot_pixel_ray(self, camera: Camera, u, v, length=None,
                       color="#d62728", line_width=2):
        import pyvista as pv
        if length is None:
            length = self.scene.size * 0.9
        o, d = camera.pixel_to_ray(u, v)
        self.plotter.add_mesh(pv.lines_from_points(np.vstack([o, o + d * length])),
                              color=color, line_width=line_width)
        return self.plotter

    add_pixel_ray = plot_pixel_ray  # unified-interface alias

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

    add_rays = plot_rays  # unified-interface alias

    # ---------------- full scene (original convenience) ---------------- #
    def plot_scene(self, obj_start=None, obj_end=None, with_frustums=True,
                   frustum_distance=None, voxels=None, voxel_threshold=None,
                   reset_camera=True, with_basemap=True):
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

    def show(self):  # original name kept
        return self.plotter.show()

    def to_html(self, path: str):
        """Export an interactive standalone HTML scene (plotter.export_html)."""
        self.plotter.export_html(path)
        print("exported html:", str(path))
        return path

    def save_image(self, path: str):
        """Save a PNG screenshot (works off-screen and interactive)."""
        self.plotter.render()
        self.plotter.screenshot(path)
        print("saving render:", str(path))
        return path

    save = save_image  # original name kept

    def close(self):
        """
        Close the VTK plotter and release its resources. Idempotent, and called
        automatically at interpreter shutdown by the finalizer -- but calling it
        explicitly (or using the visualizer as a context manager) frees things
        immediately and keeps teardown tidy.
        """
        if self._finalizer is not None:
            self._finalizer()  # runs _safe_close_plotter once; further calls no-op
        return None


# ===================================================================== #
#  PyDeck backend
# ===================================================================== #
class PyDeckVisualizer(BaseVisualizer):
    """
    PyDeck / deck.gl backend: fast interactive web maps. World points are
    converted to geographic ``[lon, lat, alt]`` via the scene CoordinateSystem,
    so everything lines up on the Protomaps basemap. Layers are accumulated and
    the ``pydeck.Deck`` is assembled lazily on ``render`` / ``to_html``.

    Requires a GPS scene (so points have a place on a real map).
    """

    def __init__(self, scene: Scene, basemap=None, *, pitch: float = 50.0,
                 bearing: float = 0.0, zoom: float | None = None):
        super().__init__(scene, basemap=basemap)
        if not scene.coords.is_gps:
            raise ValueError(
                "PyDeckVisualizer requires a GPS scene (Scene.from_gps_origin). "
                "Use PyVistaVisualizer for mock/local-metre scenes."
            )
        self.pitch = pitch
        self.bearing = bearing
        self._zoom = zoom
        self.layers: list = []

    # ---------------- geo helpers ---------------- #
    def _w2ll(self, world) -> list[float]:
        """World metres -> [lon, lat, alt] for deck.gl."""
        lat, lon, alt = self.scene.coords.from_world(np.asarray(world, float))
        return [float(lon), float(lat), float(alt)]

    def _center_lonlat(self):
        return self._w2ll(self.scene.center)[:2]

    def _fit_zoom(self) -> float:
        if self._zoom is not None:
            return self._zoom
        import math
        west, south, east, north = self.basemap.geographic_bounds() \
            if self.basemap is not None else self._scene_geo_bounds()
        lon_frac = max((east - west) / 360.0, 1e-9)
        return float(max(1.0, min(18.0, math.log2(800 / 256.0 / lon_frac))))

    def _scene_geo_bounds(self):
        lo, hi = self.scene.bounds
        z = float(lo[2])
        pts = [self._w2ll([lo[0], lo[1], z]), self._w2ll([hi[0], lo[1], z]),
               self._w2ll([hi[0], hi[1], z]), self._w2ll([lo[0], hi[1], z])]
        lons = [p[0] for p in pts]; lats = [p[1] for p in pts]
        return min(lons), min(lats), max(lons), max(lats)

    @staticmethod
    def _colormap_rgb(values, cmap="viridis"):
        import matplotlib
        vals = np.asarray(values, float)
        vmin, vmax = float(vals.min()), float(vals.max())
        span = vmax - vmin if vmax > vmin else 1.0
        norm = (vals - vmin) / span
        rgba = matplotlib.colormaps[cmap](norm)
        return (rgba[..., :3] * 255).astype(int)

    # ---------------- basemap ---------------- #
    def add_basemap(self):
        """No-op marker: the basemap style is applied when the Deck is built."""
        return self.basemap

    # ---------------- cube ---------------- #
    def add_cube(self, color=_C_CUBE):
        import pydeck as pdk
        c = self.scene.corners  # (8,3) world
        ll = [self._w2ll(p) for p in c]
        # 12 edges of the box (indices into the 8 corners)
        edges = [(0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3),
                 (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7)]
        data = [{"path": [ll[a], ll[b]]} for a, b in edges]
        self.layers.append(pdk.Layer(
            "PathLayer", data=data, get_path="path",
            get_color=_hex_to_rgb(color), width_min_pixels=1, get_width=2))
        # centre marker
        self.layers.append(pdk.Layer(
            "ScatterplotLayer", data=[{"position": self._w2ll(self.scene.center)}],
            get_position="position", get_fill_color=_hex_to_rgb(color),
            get_radius=self.scene.size * 0.01, radius_min_pixels=4))
        return self

    # ---------------- cameras ---------------- #
    def add_camera(self, camera: Camera, axis_len=None, label=True):
        import pydeck as pdk
        L = axis_len if axis_len is not None else self.scene.size * 0.12
        p = camera.position
        origin = self._w2ll(p)
        # body marker
        self.layers.append(pdk.Layer(
            "ScatterplotLayer", data=[{"position": origin}],
            get_position="position", get_fill_color=[0, 0, 0],
            get_radius=L * 0.15, radius_min_pixels=3))
        # orientation axes (forward / up / right)
        axes = [(camera.forward, _C_FWD), (camera.up, _C_UP), (camera.right, _C_RIGHT)]
        data = [{"path": [origin, self._w2ll(p + vec * L)], "color": _hex_to_rgb(col)}
                for vec, col in axes]
        self.layers.append(pdk.Layer(
            "PathLayer", data=data, get_path="path", get_color="color",
            width_min_pixels=2, get_width=3))
        if label:
            self.layers.append(pdk.Layer(
                "TextLayer", data=[{"position": origin, "text": f"cam{camera.camera_id}"}],
                get_position="position", get_text="text", get_size=14,
                get_color=[0, 0, 0], get_alignment_baseline="'bottom'"))
        return self

    def add_cameras(self, with_frustums=False, frustum_distance=None):
        for cam in self.scene.cameras:
            self.add_camera(cam)
            if with_frustums:
                self.add_frustum(cam, distance=frustum_distance)
        return self

    def add_frustum(self, camera: Camera, distance=None, color=_C_FRUST):
        import pydeck as pdk
        if distance is None:
            distance = self.scene.size * 0.6
        hw = np.tan(np.radians(camera.fov_degrees) * 0.5)
        hh = hw * camera.height / camera.width
        local = np.array([[-hw, -hh, -1], [hw, -hh, -1],
                          [hw, hh, -1], [-hw, hh, -1]], dtype=np.float32) * distance
        far = (camera.R @ local.T).T + camera.position
        far_ll = [self._w2ll(pt) for pt in far]
        apex_ll = self._w2ll(camera.position)
        rgb = _hex_to_rgb(color)
        # translucent far quad
        self.layers.append(pdk.Layer(
            "PolygonLayer", data=[{"polygon": far_ll}], get_polygon="polygon",
            get_fill_color=rgb + [60], get_line_color=rgb, stroked=True, filled=True,
            extruded=False, get_line_width=2, line_width_min_pixels=1))
        # apex -> corner edges
        edges = [{"path": [apex_ll, c]} for c in far_ll]
        self.layers.append(pdk.Layer(
            "PathLayer", data=edges, get_path="path", get_color=rgb,
            width_min_pixels=1, get_width=1.5))
        return self

    # ---------------- aim / rays ---------------- #
    def add_aim(self, camera: Camera, color=_C_FWD):
        import pydeck as pdk
        info = self.scene.camera_boresight_hit(camera)
        rgb = _hex_to_rgb(color)
        if info["enters"]:
            seg = [self._w2ll(info["entry"]), self._w2ll(info["exit"])]
            self.layers.append(pdk.Layer(
                "PathLayer", data=[{"path": seg}], get_path="path",
                get_color=rgb, width_min_pixels=3, get_width=4))
            self.layers.append(pdk.Layer(
                "ScatterplotLayer", data=[{"position": self._w2ll(info["entry"])}],
                get_position="position", get_fill_color=[255, 220, 0],
                get_radius=self.scene.size * 0.012, radius_min_pixels=4))
        else:
            seg = [self._w2ll(info["origin"]), self._w2ll(info["aim_point"])]
            self.layers.append(pdk.Layer(
                "PathLayer", data=[{"path": seg}], get_path="path",
                get_color=rgb, width_min_pixels=1, get_width=1))
        return info

    def add_pixel_ray(self, camera: Camera, u, v, length=None, color="#d62728"):
        import pydeck as pdk
        if length is None:
            length = self.scene.size * 0.9
        o, d = camera.pixel_to_ray(u, v)
        seg = [self._w2ll(o), self._w2ll(o + d * length)]
        self.layers.append(pdk.Layer(
            "PathLayer", data=[{"path": seg}], get_path="path",
            get_color=_hex_to_rgb(color), width_min_pixels=2, get_width=2))
        return self

    def add_rays(self, world_point, cameras=None, color=_C_RAY):
        import pydeck as pdk
        cams = cameras if cameras is not None else self.scene.cameras
        wp = self._w2ll(world_point)
        data = [{"path": [self._w2ll(cam.position), wp]} for cam in cams]
        self.layers.append(pdk.Layer(
            "PathLayer", data=data, get_path="path", get_color=_hex_to_rgb(color),
            width_min_pixels=1, get_width=1))
        self.layers.append(pdk.Layer(
            "ScatterplotLayer", data=[{"position": wp}], get_position="position",
            get_fill_color=[255, 220, 0], get_radius=self.scene.size * 0.008,
            radius_min_pixels=3))
        return self

    # ---------------- object path ---------------- #
    def add_object_path(self, obj_start, obj_end, color=_C_PATH):
        import pydeck as pdk
        a, b = self._w2ll(obj_start), self._w2ll(obj_end)
        self.layers.append(pdk.Layer(
            "PathLayer", data=[{"path": [a, b]}], get_path="path",
            get_color=_hex_to_rgb(color), width_min_pixels=3, get_width=3))
        self.layers.append(pdk.Layer(
            "ScatterplotLayer",
            data=[{"position": a, "color": [44, 160, 44]},
                  {"position": b, "color": [214, 39, 40]}],
            get_position="position", get_fill_color="color",
            get_radius=self.scene.size * 0.012, radius_min_pixels=4))
        return self

    # ---------------- voxels ---------------- #
    def add_voxels(self, values, threshold=None, cmap="viridis", point_size=6):
        """Render occupied voxel-cell centres as a coloured point cloud."""
        import pydeck as pdk
        values = np.asarray(values)
        nx, ny, nz = values.shape
        lo, hi = self.scene.bounds
        sx, sy, sz = (hi[0] - lo[0]) / nx, (hi[1] - lo[1]) / ny, (hi[2] - lo[2]) / nz
        mask = values > (threshold if threshold is not None else 0)
        idx = np.argwhere(mask)
        if idx.size == 0:
            return self
        cols = self._colormap_rgb(values[mask], cmap=cmap)
        data = []
        for (i, j, k), rgb in zip(idx, cols):
            world = [lo[0] + (i + 0.5) * sx, lo[1] + (j + 0.5) * sy, lo[2] + (k + 0.5) * sz]
            data.append({"position": self._w2ll(world), "color": [int(c) for c in rgb]})
        self.layers.append(pdk.Layer(
            "PointCloudLayer", data=data, get_position="position",
            get_color="color", point_size=point_size))
        return self

    # ---------------- output ---------------- #
    def _build_deck(self):
        import pydeck as pdk
        lon, lat = self._center_lonlat()
        view_state = pdk.ViewState(longitude=lon, latitude=lat, zoom=self._fit_zoom(),
                                   pitch=self.pitch, bearing=self.bearing)
        deck_kwargs = dict(layers=self.layers, initial_view_state=view_state)
        if self.basemap is not None:
            self.basemap.add_base_map(deck_kwargs)   # sets map_style / map_provider
        else:
            deck_kwargs["map_provider"] = "carto"
            deck_kwargs["map_style"] = pdk.map_styles.LIGHT
        return pdk.Deck(**deck_kwargs)

    def render(self):
        """Return the pydeck Deck (renders inline in a notebook)."""
        return self._build_deck()

    def to_html(self, path: str, open_browser: bool = False):
        """Export an interactive standalone HTML map (deck.to_html)."""
        deck = self._build_deck()
        deck.to_html(path, open_browser=open_browser, notebook_display=False)
        # offline Protomaps PMTiles need the pmtiles protocol injected
        spec = self.basemap.get_map_layer() if self.basemap is not None else None
        if spec is not None and getattr(spec, "pmtiles_url", None):
            from src.map_manager import inject_pmtiles_support
            with open(path, "r", encoding="utf-8") as f:
                html = f.read()
            html = inject_pmtiles_support(html, getattr(self.basemap, "theme", "light"))
            with open(path, "w", encoding="utf-8") as f:
                f.write(html)
        print("exported html:", str(path))
        return path

    def save_image(self, path: str):
        """
        PyDeck has no server-side screenshot. Export HTML next to ``path`` and
        let the user snapshot from the browser.
        """
        html_path = str(path).rsplit(".", 1)[0] + ".html"
        print("PyDeck cannot save a static image server-side; exporting HTML instead.")
        return self.to_html(html_path)


# ===================================================================== #
#  Factory + backward-compatible alias
# ===================================================================== #
def make_visualizer(backend: str, scene: Scene, *, basemap=None, **kwargs) -> BaseVisualizer:
    """
    Create a visualiser by backend name.

        make_visualizer("pyvista", scene, basemap=PyVistaMap(scene), off_screen=True)
        make_visualizer("pydeck",  scene, basemap=PyDeckMap(scene))
    """
    key = backend.lower()
    if key in ("pyvista", "pv"):
        return PyVistaVisualizer(scene, basemap=basemap, **kwargs)
    if key in ("pydeck", "deck"):
        return PyDeckVisualizer(scene, basemap=basemap, **kwargs)
    raise ValueError(f"unknown visualiser backend {backend!r} "
                     f"(expected 'pyvista' or 'pydeck')")


# Backward compatibility: existing code does `from src.visualize import Visualizer`
Visualizer = PyVistaVisualizer
