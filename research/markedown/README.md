# Modular Map + Visualizer System

A small, backend-switchable layer that puts the existing camera/scene library on
a real-world basemap. The **same scene-building code** runs on two backends:

| Backend     | Strength                                   | Output                         |
|-------------|--------------------------------------------|--------------------------------|
| **PyVista** | high-quality interactive 3D                | PNG screenshot + `export_html` |
| **PyDeck**  | fast interactive web map (deck.gl)         | `deck.to_html`                 |

Both support an **online** and an **offline / pre-downloaded** mode, and the
basemap layer is designed so a future **GeoServer WMTS** backend drops in with
almost no changes elsewhere.

---

## 1. Layout

```
src/
  map_manager.py     # basemaps:  BaseMap → PyVistaMap, PyDeckMap, GeoServerMap (stub)
  visualize.py       # drawing:   BaseVisualizer → PyVistaVisualizer, PyDeckVisualizer
  scene.py           # (existing) Scene + cameras
  camera.py          # (existing) Camera
  coordinates.py     # (existing) mock / GPS coordinate system
  geometry.py        # (existing) rotations + GPS↔ENU
demo_scene_inline_cameras.py   # one script, both backends (env-var switches)
demo_pyvista.ipynb             # notebook walkthrough — PyVista
demo_pydeck.ipynb              # notebook walkthrough — PyDeck
```

Two ideas keep it simple:

* **A basemap = "what the ground is".** `PyVistaMap` / `PyDeckMap` / `GeoServerMap`
  share one interface — `set_offline_mode()`, `get_map_layer()`, `add_base_map()` —
  but each returns whatever its backend needs (a textured plane, a deck.gl style,
  a tile layer).
* **A visualizer = "how the scene is drawn".** `PyVistaVisualizer` /
  `PyDeckVisualizer` share the `BaseVisualizer` interface (`add_cube`,
  `add_camera`, `add_frustum`, `add_rays`, `add_voxels`, …) plus one
  `build_scene(...)` template that drives both backends identically. The
  visualizer knows which basemap type it pairs with, so **your code never
  branches on the backend.**

Everything heavy (`pyvista`, `pydeck`, `PIL`, `requests`) is imported lazily
inside the methods that need it, so importing a module never drags in a backend
you are not using.

---

## 2. Quick start

```python
import numpy as np
from src.scene import Scene
from src.map_manager import make_basemap
from src.visualize import make_visualizer

# A GPS-anchored scene (PyDeck always needs GPS; PyVista accepts GPS or mock).
scene = Scene.from_gps_origin(47.90, 1.90, 100.0, size=4000, center_offset=(0, 0, 2000))
lo, hi = scene.bounds
for i, x in enumerate(np.linspace(lo[0], hi[0], 2)):
    scene.add_camera(scene.coords.from_world([x, lo[1], 0.0]),
                     azimuth=0, elevation=30, camera_id=i)

backend = "pydeck"                                   # or "pyvista"
basemap = make_basemap(backend, scene)               # online by default
viz     = make_visualizer(backend, scene, basemap=basemap)

viz.build_scene(with_frustums=True, frustum_distance=4000)
viz.to_html("scene.html")
```

`make_basemap` and `make_visualizer` are the only two factories you need. The
notebooks show the full version (object path, voxels, per-camera aim + pixel
ray).

---

## 3. Switching backends

**Change one word.** Pass `"pyvista"` or `"pydeck"` to both factories:

```python
basemap = make_basemap("pyvista", scene)             # textured ground plane
viz     = make_visualizer("pyvista", scene, basemap=basemap, off_screen=True)
viz.build_scene(with_frustums=True)
viz.save_image("scene.png")                          # PyVista: PNG …
viz.to_html("scene.html")                            # … and/or interactive HTML
```

```python
basemap = make_basemap("pydeck", scene)              # deck.gl + Protomaps
viz     = make_visualizer("pydeck", scene, basemap=basemap)
viz.build_scene(with_frustums=True)
viz.to_html("scene.html")                            # PyDeck: web map HTML
```

In `demo_scene_inline_cameras.py` the choice is an env var, so you don't touch
the code at all:

```bash
python demo_scene_inline_cameras.py                  # default: pyvista
BACKEND=pydeck  python demo_scene_inline_cameras.py
BACKEND=pyvista python demo_scene_inline_cameras.py
```

Backend-specific notes:

* **PyVista** wants a working VTK/OpenGL stack. Headless? set
  `PYVISTA_OFF_SCREEN=1` (the demo does this for you) and use the PNG/HTML
  exports.
* **PyDeck** requires a **GPS** scene (there is no map under a mock scene). If
  you hand it a mock scene it raises a clear `ValueError`.
* A handful of PyVista-only extras (`plot_pixel_hit`, `plot_pixel_cone`, the
  whole original `plot_*` API) stay available on `PyVistaVisualizer`; the demo
  guards them with `isinstance(viz, PyVistaVisualizer)`.

> Backward compatibility: `from src.visualize import Visualizer` still works —
> `Visualizer` is now an alias for `PyVistaVisualizer`, and every original
> `plot_*` method is unchanged.

---

## 4. Offline / pre-downloaded mode

Set `offline=True` and point each backend at a **local file**. The logic is
explicit: in offline mode a missing file raises `FileNotFoundError` with a hint,
rather than silently hitting the network.

### PyVista — a local raster

```python
basemap = make_basemap("pyvista", scene, offline=True,
                       raster_path="assets/ground.png")   # PNG or GeoTIFF
```

The raster is textured onto a ground plane covering the scene footprint. Online
mode (`offline=False`) instead downloads + caches XYZ tiles into
`basemap_cache/basemap.png`; you can override the source with
`url_template="https://.../{z}/{x}/{y}.png"` and `zoom=...`.

To pre-download a raster for offline use, run once while online (the cached PNG
in `basemap_cache/` is then your `raster_path`), or export a GeoTIFF for your
area from any GIS source.

### PyDeck — a local PMTiles file

```python
basemap = make_basemap("pydeck", scene, offline=True,
                       pmtiles_path="assets/area.pmtiles")
```

`to_html` then injects the PMTiles protocol + Protomaps theme into the page, so
the exported HTML renders with **no network at all**.

Get a PMTiles extract for your area with the
[`pmtiles`](https://github.com/protomaps/go-pmtiles) CLI:

```bash
pmtiles extract https://build.protomaps.com/20240101.pmtiles area.pmtiles \
  --bbox=1.87,47.88,1.93,47.92        # west,south,east,north
```

PyDeck online modes (`offline=False`):

* **with a Protomaps key** → `make_basemap("pydeck", scene, api_key="...")`
  uses the Protomaps hosted vector style.
* **without a key** → a keyless CARTO positron basemap, so the map always
  renders while you are getting set up.

In `demo_scene_inline_cameras.py`:

```bash
BACKEND=pydeck  OFFLINE=1 LOCAL_PMTILES=assets/area.pmtiles python demo_scene_inline_cameras.py
BACKEND=pyvista OFFLINE=1 GROUND_RASTER=assets/ground.png   python demo_scene_inline_cameras.py
```

---

## 5. Adding GeoServer WMTS later (architecture notes)

A WMTS basemap is **just another `BaseMap`** — nothing in the visualizer or demo
has to change. `src/map_manager.py` already ships a `GeoServerMap` stub showing
the shape:

```python
gmap = make_basemap("geoserver", scene,
                    base_url="https://my.geoserver/geoserver/gwc/service/wmts",
                    layer="my:orthophoto")

viz = make_visualizer("pyvista", scene, basemap=gmap)   # works unchanged
viz.build_scene()
```

Why it slots in cleanly:

* **WMTS is raster**, so `GeoServerMap` reuses the exact pieces `PyVistaMap`
  already uses — `download_xyz_basemap(...)` to stitch tiles and
  `build_ground_plane(...)` to texture them. For the web backend it exposes
  `as_pydeck_tile_layer()` returning a deck.gl `TileLayer`. No new drawing code.
* It implements the **same `BaseMap` contract** (`get_map_layer()`,
  `add_base_map()`, `set_offline_mode()`), so the factory and both visualizers
  treat it like any other basemap.
* `make_basemap("geoserver", ...)` is already wired, so adoption is one factory
  argument.

What the stub leaves as TODO for a real deployment: building the exact WMTS
`GetTile` KVP/REST URL for your GeoServer + gridset, optional `GetCapabilities`
parsing, and auth headers. Those are isolated inside `GeoServerMap` — the rest
of the system never needs to know.

---

## 6. Requirements

```
numpy
# PyVista backend:
pyvista                # + a working VTK/OpenGL stack
Pillow                 # raster basemaps
requests               # tile download (online mode)
rasterio               # optional, only for GeoTIFF rasters
# PyDeck backend:
pydeck
matplotlib             # voxel / colormap helpers
```

Install only what your backend needs — the modules import fine with `numpy`
alone and pull the rest in lazily.