# Scene Inspector

> Lives in `services/dashboard/`. Docker commands run from the repository root,
> against `compose.yaml` (service `dashboard`).

A clean Flask dashboard for a geospatial scene: a sidebar of toggles on the
left, a large interactive deck.gl map on the right, and **live updates over
WebSockets** — flipping a toggle adds/removes map layers instantly, with no
page reload and without moving the camera.

Ships with a self-contained demo scene so it runs immediately; your real data
plugs in at two clearly marked spots.

---

## What's in the box

```
services/dashboard/
├── app.py              # Flask + SocketIO entry point and routes (+ /api/sphere)
├── config.py           # env-based config (host, port, GeoServer, terrain, video)
├── models.py           # LayerState + LayerSpec (shared server/client vocabulary)
├── scene_source.py     # SceneSource interface + DemoSceneSource  ← integration point #1 (data)
├── scene_json_source.py# JsonSceneSource: a scene.json + camera JSONs
├── hub_client.py       # live websocket link to the camera hub (reconnecting)
├── hub_source.py       # hub scenes/cameras → SceneSource (via JsonSceneSource)
├── py_deck_map.py      # PyDeckMap: geometry → deck.gl LayerSpecs  ← integration point #2 (rendering)
├── dashboard.py        # Dashboard: owns state, builds snapshots/updates
├── socket_events.py    # WebSocket handlers (connect, toggle_layer, start/stop_sphere)
├── realtime.py         # SpherePusher: server → client live push (computed in Python)
├── geoserver_client.py # optional: pull GeoServer WFS features as a deck.gl layer
├── templates/
│   └── index.html      # sidebar (Scene / Cameras / Layers / Environment) + map
├── static/
│   ├── css/dashboard.css
│   └── js/
│       ├── deck_layers.js   # LayerSpec → deck.gl layer (incl. 3D sphere mesh)
│       └── dashboard.js     # map init, terrain, GeoServer, sockets, live push
├── test/
│   ├── manual_push_test.py  # runnable check for the server → client push
│   └── hub_import_test.py   # runnable check of the camera-hub import
├── requirements.txt
├── Dockerfile          # built by the root compose.yaml (service "dashboard")
└── videos/             # (future) per-camera clips, mounted as a volume (root compose.yaml)
```

### How it fits together

```
SceneSource ──(lng/lat geometry)──▶ PyDeckMap ──(LayerSpecs)──▶ Dashboard
                                                                    │
                                                  socket_events (real-time)
                                                                    │
   browser ◀── snapshot / layers_updated ── Flask + Flask-SocketIO ─┘
      │
   deck_layers.js builds deck.gl layers → MapboxOverlay.setProps({layers})
```

The server never ships deck.gl objects or HTML over the socket — only small
JSON `LayerSpec`s (`{ id, deck_type, data, props }`). That keeps the protocol
readable and lets layer toggles patch the map in place instead of rebuilding
it, so the camera never jumps.

---

## Run it locally

Requires Python 3.10+.

```bash
cd services/dashboard
python -m venv .venv && source .venv/bin/activate   # optional
pip install -r requirements.txt
python app.py
```

Open **http://localhost:5000**. Toggle the layers in the sidebar and watch the
map update live. (Open it in two tabs — toggles stay in sync, because updates
are broadcast.)

## Run it with Docker Compose

```bash
# from the repository root
docker compose up --build dashboard            # also starts the hub (depends_on)
docker compose up --build --no-deps dashboard  # the web app only
```

Open **http://localhost:5000**.

With `--no-deps` only the web app runs. The `services/dashboard/videos` folder
is mounted read-only at `/app/videos`, ready for the camera-preview feature — no
rebuild needed when you add clips later.

Inside Compose the dashboard reaches the hub by service name, `ws://hub:8765` /
`http://hub:8080`. To point it elsewhere, set `HUB_WS_URL` / `HUB_HTTP_URL` in
the root `.env` (see `.env.example`), e.g. `ws://host.docker.internal:8765` /
`http://host.docker.internal:8080` for a hub running on the Docker host.

---

## Live import from the camera hub

The camera hub (`services/camera-hub`) owns the real scenes and camera poses. On
startup the dashboard opens a websocket to it, asks once for everything, and
then re-imports whenever the hub reports a change — a camera added, moved,
paused or removed shows up on the map within a second, with no polling and no
page reload. Open dashboards are updated by the same `scene_reloaded` broadcast
the file import uses.

```bash
pip install -r requirements.txt          # brings in `websockets`
HUB_WS_URL=ws://localhost:8765 python app.py
```

| variable | default | meaning |
|---|---|---|
| `HUB_ENABLED` | `1` | set `0` to ignore the hub entirely |
| `HUB_WS_URL` | `ws://localhost:8765` | the hub's websocket API |
| `HUB_HTTP_URL` | `http://localhost:8080` | its REST port, used to build each camera's MJPEG/snapshot URL |
| `HUB_RECONNECT_S` | `5` | delay between reconnection attempts |

The host is the hub **as seen from this service**: `localhost` on the same
machine, its LAN IP from another, the compose service name from a sibling
container. Never `0.0.0.0`.

`GET /api/hub` says whether the link is up and what came in last:

```json
{"connected": true, "updates": 3, "last_error": null,
 "scene": {"scenes": [{"scene_id": "scene_77da73b5", "name": "North approach", "cameras": 3}],
           "cameras": [{"id": "cam_05d57122", "name": "north_east", "kind": "file", "state": "live"}]}}
```

### Picking a scene

The sidebar starts with the **Scene** panel, which answers "what am I looking
at, and what else could I look at?".

```
Scene
  ● North approach                    <- what is on the map
    3 cameras · 3 streaming · 4.0 km box
  [ Import scene ]  [ Fit scene ]
  ┌ pick a scene to put it on the map ─────────┐
  │ ● North approach  3 cameras · 3 live · 4 km │
  │ ● South gate      2 cameras · 800 m     load│
  │   All scenes      2 scenes · 5 cameras  load│
  └─────────────────────────────────────────────┘
  + Add scene from files
```

**Import scene** lists what the hub is offering. Choosing one puts it on the
map: its watched area as a shaded footprint (and the box above it, when the map
is pitched), its cameras, their frustums, and the first few live streams pinned
to the cameras they come from. The map flies there; the picker closes.

Everyone watching the dashboard follows the choice — the server rebuilds the
scene and broadcasts it, so two people never argue about which scene is on
screen. **All scenes** shows every hub scene at once, which is also the state
the dashboard starts in.

**Add scene from files** is the old route, folded into a drawer: a `scene.json`
plus camera JSONs, loaded by hand. Doing that suspends the hub — it keeps
reporting, and the picker keeps listing its scenes, but it stops replacing the
map behind your back until you pick a hub scene again.

What the import does, and where:

- **`hub_source.py:HubImport`** — what the hub has said and which scene is
  chosen. Both the background refresh and the picker build their scene through
  it, so a click and an update cannot disagree.
- **`socket_events.py:publish_scene`** — the single road to the map. Every
  reload (hub refresh, picker, file import) goes through it and carries who did
  it and whether to move the map: a person picking a scene gets flown there, a
  background refresh of the scene already on screen does not.
- **`hub_client.py`** — the connection. A daemon thread, reconnecting, that
  calls back with each fresh `list` reply. It never subscribes to frames: only
  the scene and the poses are wanted, and registry events are broadcast to every
  client regardless.
- **`hub_source.py`** — the translation. Hub shapes become the dashboard's
  scene/camera JSON and are fed to `JsonSceneSource`, so hub data goes through
  exactly the same frustum, overlap and voxel-grid code as a hand-written
  `scene.json`. A camera's `gps` fixes its position and `range_m` its reach;
  everything the hub derives (`enu`, `cone`, `axis`) is recomputed here so the
  drawing and the analysis cannot disagree.

A camera's stable `uid` becomes its dashboard id, its scene-local label becomes
the display name, and each record also carries `scene`, `kind`, `enabled`,
`stream_state`, `stream_url` and `hub_stream_url`. File-backed cameras report
the mp4 they play, so `/api/videos` matches previews by name instead of
guessing.

### Watching a camera

The **Cameras** panel lists everything in the current scene: colour chip, name,
position and — for hub cameras — whether it is actually streaming. **Show
streams** pins every live feed to the map at once; **Hide streams** clears them.

Press **▶** on a camera row and its picture is pinned to that camera on the map.
For a hub camera that is the **live MJPEG feed**, straight from the hardware; a
badge in the card header shows what the hub says about it (`live`,
`reconnecting`, `paused`). When the camera also has a recorded clip, **⇄**
switches between the two.

The browser fetches the stream from *this* service, not the hub:

```
<img src="/api/cameras/<uid>/stream.mjpg">   → proxied to HUB_HTTP_URL
<img src="/api/cameras/<uid>/snapshot.jpg">  → one frame
```

That keeps the card same-origin — no CORS, no mixed content — and means the hub
only has to be reachable from the dashboard, not from every browser on the
network. Only uids the hub reported are proxied, so the endpoint can't be used
to reach the rest of the hub's API. `HUB_STREAM_TIMEOUT_S` (default 20 s) drops
a feed that stops sending, and the card says why.

Live cards survive hub updates: a pose change re-imports the scene without
restarting the stream or moving the map, and a card only closes when its camera
actually disappears.

If the hub is down the dashboard still starts, keeps retrying in the background,
and shows whatever `default_load/` held. If `websockets` isn't installed the
import is skipped and the log says so.

---

## Layers, and what they cost

The map has to stay smooth while a detector streams voxels into it, so each
layer is built to be cheap in the way that matters for it.

**Frustum overlap** — which grid cubes 2+ cameras can both see. The count is
computed over the cubes inside the frustums' bounding box, in one vectorised
pass per camera (numpy, which pydeck already brings in; there is a pure-Python
fallback that produces identical output). Cubes stacked with the *same* count
leave as one taller column, so a solid region is one record instead of thirty —
the same picture for a tenth of the payload. On the 4 km demo scene: 2 079
covered cells become 219 columns, 23 KB instead of ~220 KB.

It is also **computed only when the layer is switched on**. The colour key
doesn't depend on the analysis, so the sidebar can show it either way; the cube
count appears once you switch it on. Before, every hub update re-ran the
analysis for a layer nobody was looking at — a scene rebuild is now 0.5 ms
instead of ~9 ms, several times a minute.

**Live detections** — pushed from the detection server (`send_voxels.py`), a
`voxel_update` at a few Hz. The browser rebuilds *only* the layer that changed:
deck.gl layers are cached by the spec object they were built from, and handing
back the same instance tells deck.gl nothing changed. A voxel frame no longer
re-uploads the frustums, the scene box and the camera domes.

**Depth and translucency** — anything see-through (the scene footprint, the box
edges, the frustum hulls) is drawn without writing to the depth buffer.
Otherwise the near wall of the scene box silently hides everything inside it as
soon as you look from outside the box — cameras included. The camera *pins* go
one further and ignore depth entirely: a marker you can't find is not a marker.
The 3D dome under each pin keeps normal depth, so close-up the geometry still
reads correctly.

---

## Plug in your own scene

There are exactly two integration points; the rest of the app is untouched.

**1. Your geometry — `scene_source.py`.**
Implement `SceneSource` against your `scene.py` / `camera.py` / `geometry.py`,
returning the documented lng/lat/alt record shapes:

```python
class ProjectSceneSource(SceneSource):
    def center(self):   ...   # {"longitude": ..., "latitude": ...}
    def cameras(self):  ...   # [{"id", "name", "position": [lng,lat,alt]}, ...]
    def frustums(self): ...   # [{"camera_id", "path": [[lng,lat,alt], ...]}, ...]
    def voxels(self):   ...   # [{"position": [lng,lat], "elevation": m, "color": [r,g,b,a]}, ...]
    def rays(self):     ...   # [{"from": [...], "to": [...], "color": [r,g,b,a]}, ...]
```

Then swap it in `app.py`:

```python
scene = ProjectSceneSource(...)   # instead of DemoSceneSource()
```

**2. Your rendering — `py_deck_map.py`.**
This is the dashboard's version of your existing `PyDeckMap`. If you already
build `pydeck.Layer` objects, either forward each `layer.to_json()` (and mirror
it in `deck_layers.js`) or port the per-category styling into the `_frustums` /
`_voxels` / `_rays` / `_cameras` methods. Layer colours live here and match the
sidebar swatches.

---

## Terrain (hills and mountains)

The **Terrain** toggle (Environment section, on by default) turns on MapLibre's
native terrain plus a hillshade layer, using a terrarium-encoded DEM. The
default DEM is AWS's public open elevation tiles — no key. Point `TERRAIN_DEM_URL`
(in `config.py`) at your own DEM, including one published from GeoServer as
terrain-RGB, if you prefer.

One thing to know: **deck.gl objects keep their own absolute altitude and do
not drape onto terrain.** Over tall terrain an object at `z = 0` sits at sea
level (so it can end up under a hill). To pin geometry to the ground, add the
sampled ground height to your `z`:

```js
const ground = map.queryTerrainElevation([lng, lat]) ?? 0;
const z = ground + heightAboveGround;
```

The demo scene sits near sea level (San Francisco), so it lines up without an
offset; relocate it and you'll want the offset above.

## GeoServer

Two independent integration paths — use either or both.

**Imagery overlay (WMS) — already wired.** The **GeoServer imagery** toggle adds
a WMS raster overlay via MapLibre (browser-side, no server round-trip). Set your
endpoint in `config.py`:

```python
GEOSERVER_WMS_URL    = "https://your-host/geoserver/wms"
GEOSERVER_WMS_LAYERS = "workspace:layer"
```

The default points at a public demo GeoServer (`topp:states`) so the toggle does
something out of the box — it happens to cover the demo scene's location; zoom
out to see the polygons. CORS must be enabled on GeoServer for the browser to
fetch tiles directly; otherwise proxy it through Flask.

**Feature data (WFS) → deck.gl — ready-made helper.** `geoserver_client.py`
fetches features as GeoJSON and wraps them as a `GeoJsonLayer` spec, so they flow
through the same pipeline as everything else:

```python
from geoserver_client import fetch_wfs_geojson, geojson_layer_spec

geojson = fetch_wfs_geojson("https://your-host/geoserver/wfs",
                            type_name="workspace:layer", max_features=500)
spec = geojson_layer_spec(geojson)
socketio.emit("dynamic_layer", spec.to_dict())   # push live, or
# return it from PyDeckMap.build() to make it a normal toggle layer.
```

It's deliberately not wired into startup, so the app never depends on a
reachable WFS to boot.

---

## Real-time: compute in Python, plot live (server → client push)

The toggles are *client → server*. The **Live sphere** toggle (Compute section)
is the other direction: `realtime.py` runs a background loop that computes a
position and **pushes** a `LayerSpec` to every browser as a `dynamic_layer`
event. The client keeps pushed layers separate from the toggle layers and merges
them, so a live update never disturbs your toggles or the camera. The sphere is a
real 3D mesh (`SimpleMeshLayer`), with an automatic fallback to a shaded point if
the mesh module isn't present.

**This is the seam for your own computation.** Replace the marked block in
`realtime.py._loop` with a call into `scene.py` and emit whatever it produces —
swap the sphere `LayerSpec` for a `PathLayer`, `LineLayer`, point cloud, etc.

```python
# realtime.py — inside _loop(), replace the demo block:
x, y, z = self.scene.probe(t)              # your computation
lng, lat, alt = your_local_to_lnglat(x, y, z)
```

### Manually test the push

A runnable check connects as a Socket.IO client, starts the sphere, verifies
frames arrive with changing positions, then stops it — no browser needed.

```bash
# Terminal 1 — start the server
python app.py

# Terminal 2 — run the test
pip install "python-socketio[client]"
python test/manual_push_test.py                  # localhost:5000, 10 frames
python test/manual_push_test.py --frames 15 --url http://127.0.0.1:5000
```

It prints each frame's position and exits `0` on success, `1` on failure.

You can also drive the push over plain HTTP (handy for a quick curl check or the
browser toggle reflects it live):

```bash
curl -X POST http://localhost:5000/api/sphere/start
curl -X POST http://localhost:5000/api/sphere/stop
```

---

## Adding video previews later (no major refactor)

The structure is already set up for a per-camera HTML5 video panel with a
switchable folder. Everything below is additive.

1. **Data is already delivered.** The connect `snapshot` includes
   `cameras: [{id, name, position}]` (see `Dashboard.snapshot`). No backend
   change needed to know which cameras exist.

2. **Serve the files.** Already in place: the `/videos/<path>` route in `app.py`
   serves them (`send_from_directory` on `Config.VIDEO_FOLDER`). Clips already
   mount at `/app/videos` via the root `compose.yaml` (service `dashboard`).

3. **Render the players.** Fill in `renderCameraPreviews(cameras)` in
   `dashboard.js` (a ready-to-use stub is in the file) and remove `hidden` from
   the `#camera-previews` section in `index.html`. It iterates the camera list
   and drops one `<video src="/videos/<folder>/<id>.mp4">` per camera.

4. **Switch folders live (optional).** Emit `set_video_folder` from the folder
   input and handle it in `socket_events.py` (stub included), broadcasting
   `video_folder_changed` so every client re-points its players.

Because the camera list and the map layers share the same `SceneSource`, the
video panel and the map stay consistent automatically.

---

## Notes

- **Async mode** is `threading` for minimal dependencies — fine for a control
  dashboard and the ~10 Hz push. For many concurrent clients or a higher push
  rate, install `eventlet` or `gevent`, set `async_mode` accordingly in
  `app.py`, and run behind `gunicorn`.
- **Base map** is a free CARTO style via MapLibre — no API token required.
- **Terrain** uses public AWS DEM tiles by default. deck.gl objects don't drape
  onto terrain automatically — see the Terrain section for the one-line ground
  offset.
- **GeoServer** tiles are fetched by the browser, so the server needs internet
  to *you* only for the app itself; GeoServer just needs to be reachable from
  the browser (and CORS-enabled) or proxied through Flask.
- **3D sphere** uses `SimpleMeshLayer`; if that module isn't in the loaded
  deck.gl bundle, `deck_layers.js` falls back to a shaded point automatically.
- **No build step / browser storage.** Libraries load from CDNs; all state is
  held in memory and on the server.
