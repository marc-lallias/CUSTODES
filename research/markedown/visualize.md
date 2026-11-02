# `visualize.py` — Reference & Examples

Backend-agnostic scene visualisation. All scene-drawing logic (cube, cameras,
rays, frustums, aim lines, object paths, voxels) lives here behind a common
interface, so the same code renders through two very different backends:

```
BaseVisualizer            shared interface + build_scene() template
  ├── PyVistaVisualizer   high-quality 3D (PyVista / VTK) → PNG + export_html
  └── PyDeckVisualizer    interactive web map (PyDeck / deck.gl) → to_html
make_visualizer(backend, scene, basemap=...)   factory
```

The visualizer **never** downloads tiles or reads rasters — that belongs to the
basemap provider (`map_manager.py`). A visualizer just asks its basemap to
attach itself via `add_basemap()`.

> **Import note:** only `numpy` is needed to import this module. `pyvista`,
> `pydeck`, and `matplotlib` are imported lazily inside the backend that uses
> them, so importing never drags in a backend you aren't using.

---

## Table of contents

1. [The 30-second version](#1-the-30-second-version)
2. [Creating a visualizer](#2-creating-a-visualizer)
3. [`build_scene()` — draw everything at once](#3-build_scene--draw-everything-at-once)
4. [The shared primitive API](#4-the-shared-primitive-api)
5. [Per-camera detail (aim + pixel ray)](#5-per-camera-detail-aim--pixel-ray)
6. [Object paths and rays](#6-object-paths-and-rays)
7. [Voxels](#7-voxels)
8. [Output: HTML, PNG, inline](#8-output-html-png-inline)
9. [PyVista-only extras](#9-pyvista-only-extras)
10. [How the abstraction works (for extenders)](#10-how-the-abstraction-works-for-extenders)
11. [Backward compatibility](#11-backward-compatibility)
12. [Gotchas](#12-gotchas)

---

## 1. The 30-second version

The whole point: write the scene **once**, switch the backend with **one word**.

```python
import numpy as np
from src.scene import Scene
from src.map_manager import make_basemap
from src.visualize import make_visualizer

# A GPS-anchored cube with two cameras.
scene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0, 0, 2000))
lo, hi = scene.bounds
for i, x in enumerate(np.linspace(lo[0], hi[0], 2)):
    scene.add_camera(scene.coords.from_world([x, lo[1], 0.0]),
                     azimuth=0, elevation=30, camera_id=i)

backend = "pydeck"                              # ← change to "pyvista" — nothing else moves
basemap = make_basemap(backend, scene)
viz     = make_visualizer(backend, scene, basemap=basemap)

viz.build_scene(with_frustums=True, frustum_distance=4000)
viz.to_html("scene.html")
```

**Why it matters:** your application code calls `build_scene`, `add_aim`,
`add_voxels`, `to_html` — names that mean the same thing on both backends. It
never does `if backend == ...`. The visualizer knows which basemap it pairs with
and how to draw each primitive in its own world.

---

## 2. Creating a visualizer

Use the factory rather than constructing the classes directly — it keeps the
backend name in exactly one place.

```python
from src.visualize import make_visualizer

# PyVista: high-quality 3D. off_screen=True for headless / CI (no window).
viz = make_visualizer("pyvista", scene, basemap=basemap, off_screen=True)

# PyDeck: interactive web map. pitch/bearing/zoom are optional camera framing.
viz = make_visualizer("pydeck", scene, basemap=basemap, pitch=50, bearing=0)
```

Signatures the factory forwards to:

```python
PyVistaVisualizer(scene, basemap=None, *, off_screen=False, window_size=(960, 800))
PyDeckVisualizer (scene, basemap=None, *, pitch=50.0, bearing=0.0, zoom=None)
```

**Purpose of each backend's extra kwargs:**

* PyVista `off_screen` — render without opening a window (set this on servers).
* PyVista `window_size` — pixel size of the render / screenshot.
* PyDeck `pitch` / `bearing` — tilt and rotation of the initial map view.
* PyDeck `zoom` — override the auto-fit zoom if you want a fixed framing.

> **PyDeck requires a GPS scene.** A `Scene.mock(...)` has no place on a real
> map, so `PyDeckVisualizer` raises a clear `ValueError`. Use PyVista for
> mock / local-metre scenes.

`basemap` is optional. Without one you still get the geometry — PyVista on a
blank background, PyDeck on a default keyless basemap.

---

## 3. `build_scene()` — draw everything at once

This is the shared "draw the whole scene" entry point. It lives on the base
class and is written **once**, calling only primitives each backend implements.

```python
viz.build_scene(
    with_basemap=True,        # attach the basemap (if one was supplied)
    with_frustums=True,       # draw each camera's view frustum
    frustum_distance=4000,    # how far frustums extend, in metres
    obj_start=scene.center + np.array([-300, -200,  100], np.float32),
    obj_end  =scene.center + np.array([ 300,  200, -100], np.float32),
    voxels=(np.random.rand(8, 8, 8) > 0.85).astype(np.float32),
    voxel_threshold=0.0,
)
```

What it does, in order: basemap → cube → cameras (+ optional frustums) →
optional object path → optional voxels. Everything past `with_frustums` is
optional; omit `obj_start`/`obj_end` and `voxels` to skip them.

It returns `self`, so you can chain:

```python
viz.build_scene(with_frustums=True).to_html("scene.html")
```

**Why it's a template method:** the high-level flow ("what a full scene
contains") is identical for every backend, so it's defined once on
`BaseVisualizer`. Only the low-level primitives differ per backend. Add a third
backend and `build_scene` works for it for free.

---

## 4. The shared primitive API

Every backend implements the same primitives. Call them directly when you want
finer control than `build_scene` gives.

| Method | Purpose |
|--------|---------|
| `add_basemap()` | Attach the configured basemap. |
| `add_cube()` | Draw the scene's bounding cube. |
| `add_camera(camera)` | Draw one camera (body + orientation axes + label). |
| `add_cameras(with_frustums=False, frustum_distance=None)` | Draw all cameras in the scene. |
| `add_frustum(camera, distance=None)` | Draw one camera's view frustum. |
| `add_aim(camera)` | Draw the boresight ray through the cube (entry→exit). |
| `add_pixel_ray(camera, u, v, length=None)` | Draw the ray through one pixel. |
| `add_object_path(obj_start, obj_end)` | Draw a path segment between two world points. |
| `add_rays(world_point, cameras=None)` | Draw rays from cameras to a world point. |
| `add_voxels(values, threshold=None)` | Draw an occupancy grid as coloured cells. |

Example — build a scene by hand instead of using `build_scene`:

```python
viz.add_basemap()
viz.add_cube()
for cam in scene.cameras:
    viz.add_camera(cam)
    viz.add_frustum(cam, distance=4000)
viz.to_html("scene.html")
```

**World coordinates everywhere.** You always pass **world metres** (the same
coordinate space as `scene.center`, `scene.bounds`, `camera.position`). On
PyDeck the visualizer converts those to geographic `[lon, lat, alt]` internally;
you never deal with lon/lat yourself.

---

## 5. Per-camera detail (aim + pixel ray)

Two things you typically want per camera: where its centre line ("boresight")
passes through the cube, and where a specific pixel looks. Both work on either
backend because they're computed in the `Scene`/`Camera` layer, not the backend.

```python
for cam in scene.cameras:
    viz.add_aim(cam)                 # boresight entry→exit segment through the cube
    viz.add_pixel_ray(cam, 320, 240) # ray through pixel (u=320, v=240)
```

* **`add_aim`** uses `scene.camera_boresight_hit(camera)`. If the boresight
  enters the cube it draws a bold entry→exit segment and marks the entry point;
  if it misses, it draws a thin ray so there's always something to see.
* **`add_pixel_ray`** uses `camera.pixel_to_ray(u, v)` — the actual back-projected
  ray for that pixel, accounting for the camera's FOV and orientation.

---

## 6. Object paths and rays

```python
# A straight path between two world points (e.g. a moving object's track).
start = scene.center + np.array([-300, -200,  100], np.float32)
end   = scene.center + np.array([ 300,  200, -100], np.float32)
viz.add_object_path(start, end)

# Rays from every camera converging on a single world point.
viz.add_rays(scene.center)

# ...or from a chosen subset of cameras.
viz.add_rays(scene.center, cameras=[scene.cameras[0]])
```

**Purpose:** `add_object_path` visualises a trajectory; `add_rays` shows lines of
sight (handy for checking which cameras can see a target, or for triangulation
diagrams). Endpoints are marked so direction is readable.

---

## 7. Voxels

Pass a 3-D array of values laid over the scene's bounding cube. Cells above the
threshold are drawn, coloured by value.

```python
grid = (np.random.rand(8, 8, 8)).astype(np.float32)   # any (Nx, Ny, Nz) array
viz.add_voxels(grid, threshold=0.85)                  # only cells > 0.85 are shown
```

* The grid is mapped onto `scene.bounds`; each cell sits at its proportional
  position inside the cube, regardless of grid resolution.
* Colour encodes the cell value (PyDeck uses a matplotlib colormap, default
  `viridis`; PyVista renders occupied cells as cubes).
* `threshold=None` is treated as `0` (draw any positive cell).

**Purpose:** visualise occupancy / probability volumes (e.g. a reconstruction,
a detection heat-volume) in the same frame as the cameras that produced them.

---

## 8. Output: HTML, PNG, inline

The three output methods exist on both backends, but each does the sensible
thing for its medium.

```python
# Interactive standalone HTML — works on BOTH backends.
viz.to_html("scene.html")

# Inline display:
viz.render()      # PyVista: opens a window (no-op visual if off_screen=True)
                  # PyDeck:  returns a Deck that renders inline in a notebook

# Static image:
viz.save_image("scene.png")   # PyVista: real PNG screenshot
                              # PyDeck:  no server-side screenshot — exports HTML
                              #          to scene.html and tells you to snapshot it
```

What each backend's `to_html` produces:

* **PyVista** → `plotter.export_html(...)`: a self-contained interactive 3-D
  scene.
* **PyDeck** → `deck.to_html(...)`: an interactive deck.gl web map. If the
  basemap is an **offline** Protomaps PMTiles file, `to_html` also injects the
  PMTiles protocol into the page so the file renders with **no network**.

In a Jupyter notebook, prefer `render()` for inline viewing and `to_html()` to
save a shareable file. See `demo_pydeck.ipynb` / `demo_pyvista.ipynb`.

---

## 9. PyVista-only extras

`PyVistaVisualizer` keeps the full original `plot_*` API, including a few things
that only make sense in a true 3-D renderer. These are **not** on the PyDeck
backend, so guard them if your code might run on either:

```python
from src.visualize import PyVistaVisualizer

if isinstance(viz, PyVistaVisualizer):
    for cam in scene.cameras:
        # Where pixel (320,240) hits a horizontal shell at world_z = 3000 m.
        viz.plot_pixel_hit(cam, 320, 240, world_z=3000, radius=100)
        # The full 3-D cone swept by that pixel, out to `length` metres.
        viz.plot_pixel_cone(cam, 320, 240, length=10000)
```

Other PyVista-only helpers:

| Method | Purpose |
|--------|---------|
| `plot_footprint(camera, altitude_m)` | Ground footprint the camera sees at a given altitude. |
| `plot_scene(obj_start=None, obj_end=None, with_frustums=True)` | One-shot full 3-D scene (PyVista's own convenience). |
| `plot_projection(camera, world_points, ax=None)` | 2-D matplotlib plot of world points projected into the image. |
| `save_projection(ax, path)` | Save that projection plot to a file. |
| `reset()` / `soft_reset()` / `reset_camera()` | Plotter lifecycle (hard reset / clear actors / nice default view). |

The unified `add_*` names are aliases onto these `plot_*` methods (e.g.
`add_cube` → `plot_cube`, `add_aim` → `plot_aim_in_cube`), which is why old code
using `plot_*` and new code using `add_*` both work on PyVista.

---

## 10. How the abstraction works (for extenders)

`BaseVisualizer` defines the contract; backends fill it in.

```python
from abc import ABC, abstractmethod

class BaseVisualizer(ABC):
    def __init__(self, scene, basemap=None):
        self.scene = scene
        self.basemap = basemap

    # primitives every backend MUST implement
    @abstractmethod
    def add_cube(self): ...
    @abstractmethod
    def add_camera(self, camera, **kwargs): ...
    # ...add_frustum, add_aim, add_pixel_ray, add_object_path, add_rays, add_voxels...

    # outputs every backend MUST implement
    @abstractmethod
    def render(self): ...
    @abstractmethod
    def to_html(self, path): ...
    @abstractmethod
    def save_image(self, path): ...

    # high-level flow written ONCE, shared by all backends
    def build_scene(self, *, with_basemap=True, with_frustums=True,
                    frustum_distance=None, obj_start=None, obj_end=None,
                    voxels=None, voxel_threshold=None):
        if with_basemap and self.basemap is not None:
            self.add_basemap()
        self.add_cube()
        self.add_cameras(with_frustums=with_frustums, frustum_distance=frustum_distance)
        if obj_start is not None and obj_end is not None:
            self.add_object_path(obj_start, obj_end)
        if voxels is not None:
            self.add_voxels(voxels, threshold=voxel_threshold)
        return self
```

**To add a backend** (say, a Plotly one): subclass `BaseVisualizer`, implement
the primitives + the three outputs, register it in `make_visualizer`. You write
*zero* high-level logic — `build_scene` already works because it's expressed
purely in terms of the primitives.

The PyDeck backend shows the key geo-conversion trick every map backend needs:

```python
def _w2ll(self, world) -> list[float]:
    """World metres -> [lon, lat, alt] for deck.gl."""
    lat, lon, alt = self.scene.coords.from_world(np.asarray(world, float))
    return [float(lon), float(lat), float(alt)]   # note: reorder lat/lon → lon/lat
```

`scene.coords.from_world(...)` returns `[lat, lon, alt]`, but deck.gl wants
`[lon, lat, alt]`. Every point the PyDeck backend draws goes through `_w2ll`, so
the reorder happens in exactly one place.

---

## 11. Backward compatibility

Existing scripts that imported the old single-backend visualizer keep working
unchanged:

```python
from src.visualize import Visualizer    # alias for PyVistaVisualizer

viz = Visualizer(scene)
viz.plot_cube()
viz.plot_camera(scene.cameras[0])
viz.plot_aim_in_cube(scene.cameras[0])
viz.save("scene.png")
```

`Visualizer is PyVistaVisualizer`, and every original `plot_*` method (and the
old `show()` / `save()` names) is preserved. New code can use the unified
`add_*` / `build_scene` / `to_html` interface instead.

---

## 12. Gotchas

* **PyDeck needs GPS.** `Scene.mock(...)` → `ValueError` on the PyDeck backend.
  Use PyVista for local-metre scenes.
* **Headless PyVista.** No display? Construct with `off_screen=True` (or set
  `PYVISTA_OFF_SCREEN=1`) and rely on `save_image` / `to_html`; `render()` then
  has no visible effect.
* **PyDeck `save_image` is HTML, not PNG.** deck.gl has no server-side
  screenshot, so `save_image("x.png")` writes `x.html` and tells you to snapshot
  from the browser.
* **Pass world metres, not lon/lat.** All primitives take world coordinates; the
  PyDeck backend converts internally. Handing it raw lon/lat will misplace things.
* **PyVista-only methods.** `plot_pixel_hit`, `plot_pixel_cone`,
  `plot_footprint`, `plot_projection`, `plot_scene` exist only on PyVista — guard
  with `isinstance(viz, PyVistaVisualizer)` in backend-agnostic code.
* **Voxel `threshold=None` means 0.** Any positive cell is drawn; set a threshold
  to filter.
