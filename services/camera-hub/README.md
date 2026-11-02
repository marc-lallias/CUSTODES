# Camera hub

> Lives in `services/camera-hub/`; the Raspberry Pi node is in `services/camera-node/` and the example consumer in `services/hub-consumer/`. Docker commands run from the repository root, against `compose.yaml`.

A camera fleet service in Python, organised around **scenes**.

A scene is a cube of observed space anchored to a GPS position — the volume you
want watched. Cameras live inside a scene, each with a position, an aim and a
field of view. The service streams their video, draws them on an OpenStreetMap
map with a proper FOV wedge showing where each one looks, and exposes a
websocket that other containers connect to in order to receive each camera's
scene descriptor and pose plus a live frame stream **carrying the real life
timestamp of every frame**.

```
                      ┌──────────────── camera-hub ────────────────┐
  scenes.json ───────▶│  store      scenes + cameras, persisted     │
  cameras/*.json ────▶│  registry   one frame source per camera     │
  source_mp4/*.mp4    │    ├── FileFrameSource   (mp4, paced live,  │
                      │    │                      sync restart)     │
  Raspberry Pi ──ws──▶│    └── RemoteFrameSource (ws client, clock  │
                      │         sync + pose polling)                │
                      │                                             │
                      │  Flask  :8080  console, REST, MJPEG         │──▶ browser
                      │  ws     :8765  consumer API                 │──▶ your container
                      └─────────────────────────────────────────────┘
```

## Quick start

```bash
# from the repository root
docker compose up --build                            # hub + two mock Pi nodes + dashboard + detector
docker compose up --build hub pi-mock-1 pi-mock-2    # hub + two mock Pi nodes only
docker compose --profile demo up consumer            # ...and the example consumer
```

Then open <http://localhost:8080>.

The three sample cameras load from `infra/cameras/`. To watch the consumer side (from the repository root):

```bash
python services/hub-consumer/consumer.py --url ws://localhost:8765 --all --save-dir ./captured
```

Frames land in `captured/<camera_id>/<epoch>.jpg` — the filename is the capture
time.

## Scenes and cameras

### Creating a scene

Press **+ New scene** and drag a square on the map. The square is the cube's
ground footprint; since the downstream tools only handle cubes, a dragged
rectangle is squared off using its longer side, live, so what you drag is what
you get. A dialog then asks for the name, the cube's centre height (defaulting
to half an edge, which sits the cube on the ground), the ground altitude and a
colour.

If the map is unavailable, the same dialog takes a centre latitude, longitude
and edge length typed in instead.

A scene serialises to exactly the format the rest of the project uses:

```json
{
  "center": [0.0, 0.0, 2000.0],
  "size": 4000.0,
  "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]}
}
```

| field | meaning |
|---|---|
| `coords.origin` | `[lat, lon, alt]` of the local world frame's origin. Axes are x=East, y=North, z=Up, metres |
| `center` | centre of the cube in that frame |
| `size` | edge length of the cube |

`GET /api/scenes/<id>/descriptor` returns exactly that, and the scene menu has
**Copy descriptor JSON**, so a scene built here can be handed straight to your
other tools.

### Adding cameras to a scene

**Live (Raspberry Pi).** Give the node's address; place it with east/north/up
metres from the scene origin, or press **Pick position on map**. Set the bearing
and elevation, or press **Pick aim point on map** and click what it should
watch. Set the horizontal FOV and the vertical one is derived from the aspect
ratio.

**Recorded (mp4).** Pick a file from `infra/cameras/source_mp4/` instead of an
address. Everything else is the same, so recorded feeds sit in a scene exactly
as live ones do.

**Names may repeat across scenes.** A camera's name only has to be unique inside
its own scene, so every scene can have a "north" and a "roof". Each camera also
gets a `uid` (`cam_3f2a1b9c`), which is what the streams, subscriptions and
frame headers are keyed by, and which survives a rename. API calls accept either
— a name is resolved when it is unambiguous, and an ambiguous one is refused
with the candidate uids rather than resolved to whichever came first.

Over REST:

```bash
curl -X POST localhost:8080/api/scenes/<scene_id>/cameras \
  -H 'Content-Type: application/json' -d '{
    "camera_id": "pi_roof_north",
    "kind": "remote",
    "url": "ws://192.168.1.42:8000",
    "position": [-600, -400, 10],
    "azimuth_deg": 45, "elevation_deg": 15,
    "fov_degrees": 70
  }'
```

Everything is written to `STATE_DIR/scenes.json` on every change, so a restart
restores the whole layout — scenes, camera poses, node addresses and all.

### Field of view on the map

Each camera is drawn as a wedge of its actual horizontal FOV at its actual
bearing. The wedge shortens as the camera tilts up, because that is what the
footprint does — but these cameras mostly watch the sky, and a strict projection
collapses the wedge to nothing exactly when it is the only thing showing which
way the camera faces. So the length is floored at a fraction of the range: still
ordered correctly by tilt, still visible at 80°. Past 72° a dashed ring is added
to say "this one is looking up"; past 88° the bearing carries no information at
all, so the wedge is dropped and only the ring is drawn. The **FOV cones**
checkbox turns the wedges off when the map gets busy.

### Older descriptor files

`camera_x.json` files in `CAMERAS_DIR` are imported on first start, and by
**Import descriptors** afterwards. Each becomes a scene named after the file
holding one camera at the world origin looking at the centre of the cube, which
is what that format implied. Importing twice is safe.

### Synchronised mp4 restart

The recordings stand in for cameras that would be watching the same airspace at
the same moment, so they are only useful when their timelines line up. **⟲ Sync
mp4 feeds** (or `POST /api/cameras/sync-restart`, or `{"op":"sync_restart"}`)
stops every mp4 decoder, rebuilds it, and sets frame 0's due time to a shared
instant 1.5 s out. The lead matters twice: without it the first container to
open would be seconds ahead of the last, and it also lets every decoder read and
encode frame 0 *before* the instant arrives, so each file's decode cost (tens of
ms, and different per file) never reaches the timestamps.

Measured by playback origin — `ts - media_pts`, which is immune to the
millisecond jitter of polling four endpoints in sequence — four feeds agree to
**about 6 ms**, landing on the requested instant. The remainder is thread
scheduling. Live nodes are left alone; their timing comes from their own
sensors. Each scene's action row has the same button scoped to that scene.

### Cameras that move

A camera on a mast gets re-aimed and a portable one moves, so the hub asks each
node for its own pose on connect and every 15 s. On the node, `--config-file`
points at a JSON file that is re-read whenever it changes on disk:

```json
{"position": [100, 50, 12], "azimuth_deg": 215, "elevation_deg": 25, "fov_degrees": 62}
```

**Or the project's own camera descriptor**, if that is what the node already
writes — there is no reason to make it produce a second format:

```json
{"center": [0.0, 0.0, 2000.0], "size": 4000.0,
 "coords": {"mode": "gps", "origin": [47.9012, 1.9034, 118.0]}}
```

Read the way that format means everywhere else in the project: `coords.origin`
is where the node stands, converted into its scene's frame automatically, and
`center` is what it looks at, relative to the node.

Edit either file and the map follows within a poll, no restart. Poses that came
from a node are badged **node** in the sidebar, and an unchanged reading is not
written back, so a camera positioned by hand is not quietly overwritten on every
poll.

## Timestamps

This is the part the service takes most seriously. Every frame header carries:

| field | meaning |
|---|---|
| `ts` | **the real life time of the frame, epoch seconds UTC** |
| `ts_source` | how `ts` was obtained, see below |
| `ts_device` | the capture device's own clock reading, before correction |
| `ts_error` | estimated error on `ts`, seconds |
| `media_pts` | position inside the source video, for mp4 feeds |
| `recv_ts` | when the hub received the frame |
| `send_ts` | when the hub sent it to you |

`ts_source` values, best to worst:

- `sensor_corrected` — stamped by the Pi at capture, then moved onto the hub
  clock using a measured offset. This is what you get from a healthy Pi node.
- `sensor` — stamped at capture, no offset correction available yet.
- `playback` — mp4 feed: the wall clock instant the frame was emitted. Playback
  is paced against real time, so a recording of these frames has the same
  timeline a live camera would have produced.
- `receive` — fallback when the device clock is missing or absurd (more than
  120 s from the hub's). The hub refuses to pass on a clearly wrong timestamp
  and stamps arrival instead, leaving the original in `ts_device`.

**Clock sync.** A Raspberry Pi has no RTC. If it boots without NTP its clock can
be far off, which would silently corrupt every timestamp. On connect, and every
60 s after, the hub runs an NTP style exchange with the node:

```
offset = ((t2 - t1) + (t3 - t4)) / 2
rtt    = (t4 - t1) - (t3 - t2)
```

taking the sample with the smallest round trip. The measured offset and RTT are
visible per camera in `/api/stats` and on the dashboard. On the loopback tests
here the residual was around 50 µs.

On the Pi itself, the picamera2 backend reads `SensorTimestamp`, which the
kernel takes at the *start of exposure*, and converts it to epoch — noticeably
better than stamping after the JPEG encode.

## The consumer websocket API

Connect to `ws://<host>:8765`. Control messages are JSON text; frames are binary.

```jsonc
// client -> hub
{"op": "list"}
{"op": "subscribe", "cameras": ["camera_1", "camera_2"], "payload": "jpeg", "fps": 10}
{"op": "subscribe", "cameras": "*"}          // everything, including cameras added later
{"op": "unsubscribe", "cameras": ["camera_1"]}
{"op": "describe", "camera_id": "camera_1"}
{"op": "add_camera", "camera_id": "pi_2", "scene_id": "...", "kind": "remote",
 "url": "ws://pi2:8000", "position": [0,0,5], "azimuth_deg": 90, "fov_degrees": 70}
{"op": "remove_camera", "camera_id": "pi_2"}
{"op": "create_scene", "scene": {"name": "...", "size": 4000,
                                 "coords": {"mode":"gps","origin":[47.9,1.9,100]}}}
{"op": "remove_scene", "scene_id": "..."}
{"op": "sync_restart"}                          // optional "scene_id"
{"op": "rescan"}
{"op": "ping", "t": 1785762065.1}
```

Anything that fails comes back as, with `request` naming the op that failed:

```jsonc
{"op": "error", "request": "add_camera", "message": "camera 'camera_1' already exists"}
```

`payload: "none"` sends frame headers without the JPEG bytes — useful for a
monitoring client that only wants timing. The dashboard itself uses it.

On subscribing you get the camera and the scene it belongs to, before any frame:

```jsonc
{"op": "camera_info", "camera_id": "camera_1", "scene_id": "scene_ab12cd34",
 "scene": {
   "scene_id": "scene_ab12cd34", "name": "North approach", "colour": "#ffb02e",
   "descriptor": {"center": [0,0,2000], "size": 4000.0,
                  "coords": {"mode":"gps","origin":[47.9,1.9,100.0]}},
   "origin": {"lat": 47.9, "lon": 1.9, "alt": 100.0, "mode": "gps"},
   "bounds": {"lo": [-2000,-2000,0], "hi": [2000,2000,4000]},
   "ground_polygon": [[lat, lon], ...]           // the square drawn on the map
 },
 "camera": {
   "camera_id": "camera_1", "kind": "file",
   "position": [0.0, 0.0, 0.0],                  // metres from the scene origin
   "lat": 47.9, "lon": 1.9, "alt": 100.0,
   "azimuth_deg": 0.0, "elevation_deg": 90.0, "steep": true,
   "fov_degrees": 60.0, "fov_vertical_deg": 36.0, "range_m": 3000.0,
   "cone": [[lat, lon], ...],                    // ground FOV wedge, empty when steep
   "axis": [[lat, lon], [lat, lon]],
   "pose_source": "manual",                      // or "node"
   "stream": {"kind": "file", "state": "live", "fps": 15.0, ...}}}
```

Then frames arrive as single binary messages:

```
+----------------+---------------------+------------------+
| 4 bytes uint32 | JSON header (utf-8) | JPEG bytes       |
| header length  |                     |                  |
+----------------+---------------------+------------------+
```

One message per frame, never split, so headers can't be mismatched to payloads
when several cameras interleave. Minimal client:

```python
import asyncio, json, struct, websockets

async def main():
    async with websockets.connect("ws://localhost:8765") as ws:
        await ws.recv()                                   # welcome
        await ws.send(json.dumps({"op": "subscribe", "cameras": "*"}))
        while True:
            msg = await ws.recv()
            if isinstance(msg, str):
                continue                                  # control message
            n = struct.unpack(">I", msg[:4])[0]
            header, jpeg = json.loads(msg[4:4+n]), msg[4+n:]
            print(header["camera_id"], header["ts"], header["ts_source"], len(jpeg))

asyncio.run(main())
```

Backpressure: each subscriber has a short queue and the **oldest frame is
dropped** when it fills. A slow consumer falls behind in freshness, never in
latency, and never slows the camera or the other consumers.

## REST and the dashboard

| endpoint | purpose |
|---|---|
| `GET /` | the console |
| `GET /api/health` | status, counts, hub time |
| `GET /api/state` | scenes + cameras + available videos, what the console polls |
| `GET /api/scenes` | every scene with its footprint |
| `POST /api/scenes` | create one, from `bounds` (drawn) or `size` + `coords.origin` |
| `PATCH /api/scenes/<id>` | rename, recolour, move or resize |
| `DELETE /api/scenes/<id>` | delete it and everything in it |
| `GET /api/scenes/<id>/descriptor` | the scene in the project's own format |
| `POST /api/scenes/import` | import `camera_x.json` descriptors |
| `GET /api/cameras` | every camera with pose, FOV geometry and stream stats |
| `POST /api/scenes/<id>/cameras` | add a camera to that scene |
| `PATCH /api/cameras/<id>` | re-place, re-aim, change FOV or source |
| `POST /api/cameras/<id>/move` | move it to another scene, keeping its ground position |
| `DELETE /api/cameras/<id>` | remove one |
| `POST /api/cameras/<id>/restart` | stop and start that source |
| `POST /api/cameras/sync-restart` | restart every mp4 feed onto one timeline |
| `GET /api/cameras/<id>/snapshot.jpg` | latest frame, timestamp in the `X-Frame-*` headers |
| `GET /api/cameras/<id>/stream.mjpg` | MJPEG for a browser, `?fps=` to throttle |
| `GET /api/cameras/<id>/frame.json` | latest frame's header, no pixels |
| `GET /api/map/render.png` | the rendered map, `?view=3d\|top\|flat&w=&h=` |
| `GET /api/map/scene.html` | interactive 3D scene (slow, subprocess) |
| `GET /api/map/geojson` | positions, view axes and footprints |
| `GET /api/consumers` | who is connected to the websocket API |

The console gives you: a top menu for creating scenes and cameras and for the
synchronised restart; a sidebar tree of scenes, each in its own colour with its
cameras nested under it; an interactive Leaflet map showing every scene's
footprint square, camera markers, view axes and FOV wedges, with a live snapshot
in the marker popup; the rendered PyVista views and the interactive 3D export;
and a feed grid grouped by scene, each feed carrying a **timebase** readout
(frame time, epoch, age, source, size). Per camera: edit, snapshot download,
pause, restart, remove. Per scene: add a camera, edit, sync its mp4s, copy the
descriptor JSON, open in 3D, delete.

## The map render

Rendering goes through **your own `visualize.Visualizer` and
`map_manager.Basemap`**, kept exactly as supplied as `visualize.py` and
`map_manager.py` directly in `services/camera-hub/`, with no `vendor/` folder (the
single change is making the `src.scene` / `src.camera` import fall back to
`scene_model.py`, so the hub runs without the full project on the path). Build
a Scene per descriptor, texture the OSM raster onto the ground plane, draw each
cube and each camera's frustum.

`scene_model.py` provides `Scene`, `Camera` and a GPS coords object matching the
interface your files expect. **If `src.scene` and `src.camera` are importable
they are used instead** — mount your project and the hub renders with your
geometry code, unchanged.

Each descriptor carries its own geodetic origin, so before drawing, every
scene is translated into one shared fleet frame; without that the whole fleet
stacks on a single point.

| view | what it is |
|---|---|
| `?view=3d` | perspective, cubes + frustums over the basemap |
| `?view=top` | straight down |
| `?view=flat` | 2D Pillow drawing, no VTK needed |
| `/api/map/scene.html` | **interactive** standalone scene, via `Visualizer.to_html` |

The interactive export runs in a **subprocess**. PyVista routes `to_html`
through trame, which starts a server and patches the running asyncio loop with
`nest_asyncio` — and the websocket API lives on that loop. A separate
interpreter costs a few seconds and keeps the loop untouched. It takes ~5 s and
produces about 1 MB, so it is a deliberate button, not something the dashboard
polls.

If VTK cannot get a GL context the PNG views fall back to the flat Pillow
renderer, so the dashboard always gets a picture rather than an error. Which
backend produced it is in the `X-Render-Backend` header and printed on the
image.

### Tiles and the OSM usage policy

The interactive Leaflet map is fetched by your browser and behaves like any
other web map. The **rendered** views (3D, top, flat) fetch tiles server side,
and that is subject to
[OpenStreetMap's tile usage policy](https://operations.osmfoundation.org/policies/tiles/),
which requires a User-Agent naming the application and giving a real contact.
A missing or placeholder contact earns a **403**, which is what an unconfigured
deployment runs into.

So there is no default: set it.

```yaml
environment:
  OSM_USER_AGENT: "custodes-camera-hub/1.0 (ml@yourdomain.fr)"
```

Without it the service refuses to call OSM at all rather than getting itself
blocked, logs the reason at startup, prints it on the rendered image, and
reports it in `/api/stats` — the geometry still renders, on plain ground. On a
403 or 429 it stops fetching for that render instead of hammering the server,
and does not cache the empty result, so the basemap comes back as soon as the
User-Agent is fixed.

To avoid the policy entirely, point at your own or a commercial tile server:

```yaml
  OSM_TILE_URL: "https://tiles.example.com/{z}/{x}/{y}.png"
```

Tiles are cached on the state volume and fetched one at a time. `MAP_OFFLINE=1`
never fetches at all.

## Raspberry Pi node

```bash
# on the Pi
sudo apt install -y python3-picamera2
pip install websockets opencv-python-headless numpy
python3 pi_camera_node.py --camera-id pi_roof --port 8000 --fps 15 \
  --config-file /etc/camera-pose.json
```

`--config-file` holds the pose and is re-read whenever it changes, so re-aiming
the camera needs no restart. The same values can be given as flags
(`--azimuth`, `--elevation`, `--fov`, `--position`, `--gps`) or environment
variables; the file wins where both are present.

or with Docker:

```bash
docker build -t camera-node services/camera-node   # from the repository root
docker run -d --restart unless-stopped -p 8000:8000 \
  --device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro \
  -e CAMERA_ID=pi_roof -e FPS=15 camera-node
```

Backends are tried in order — `picamera2` (CSI module), `usb` (V4L2 through
OpenCV), `file` (loop an mp4) — so the same image runs on a Pi with a camera, a
laptop with a webcam, or as a mock. Force one with `CAPTURE=`.

The node idles when nobody is connected instead of burning CPU on frames no one
reads; `ALWAYS_CAPTURE=1` disables that.

Then register it with the hub — the hub is the websocket *client* here, which
means the Pi needs no knowledge of the hub's address and works fine behind a
restart of either side.

## Configuration

| variable | default | meaning |
|---|---|---|
| `CAMERAS_DIR` | `/data/cameras` | descriptor folder |
| `VIDEO_DIR` | `$CAMERAS_DIR/source_mp4` | mock videos |
| `STATE_DIR` | `/data/state` | runtime cameras, tile cache |
| `HTTP_PORT` / `WS_PORT` | 8080 / 8765 | dashboard / consumer API |
| `WS_PUBLIC_URL` | derived | address handed to browsers and shown in the UI |
| `JPEG_QUALITY` | 80 | encode quality for mp4 sources |
| `MAX_WIDTH` | 1280 | downscale wider frames |
| `MAX_FPS` | unset | cap mp4 playback rate |
| `MAP_OFFLINE` | 0 | never fetch tiles |
| `USE_PYVISTA` | 1 | set 0 to always use the Pillow renderer |
| `OSM_USER_AGENT` | *(unset)* | **required for rendered map views**: app name + contact, per the OSM tile policy |
| `OSM_TILE_URL` | OSM | point at a different tile server |
| `OSM_TILE_URL` | OSM standard | tile template, for a self hosted or paid tile server |
| `TILE_WORKERS` | 4 | parallel tile fetches, capped at 8 |
| `LOG_LEVEL` | INFO | |

## Layout

```
(repository root)
├── compose.yaml              every service; replaces the old per-folder docker-compose.yml
├── infra/cameras/            cameras.json + source_mp4/camera_0.mp4 … camera_3.mp4
├── services/
│   ├── camera-hub/
│   │   ├── Dockerfile, requirements.txt, run.sh
│   │   ├── app.py                entrypoint: loop + websocket server + Flask thread
│   │   ├── protocol.py           the binary frame format, shared by everything
│   │   ├── model.py              Scene + CameraSpec: cubes, poses, FOV geometry
│   │   ├── store.py              the config authority, persisted to scenes.json
│   │   ├── geo.py                ENU/geodetic/mercator maths
│   │   ├── registry.py           one frame source per camera, reconciled to the store
│   │   ├── hub_ws.py             the consumer websocket API
│   │   ├── web.py                REST, MJPEG, snapshots, GeoJSON
│   │   ├── mapview.py            OSM tiles + render via visualize.py/map_manager.py, Pillow fallback
│   │   ├── scene_model.py        Scene/Camera/coords matching the project's interface
│   │   ├── src_shim.py           stand-in `src` package (scene_model) when the real one is not importable
│   │   ├── render_scene_html.py  interactive export, run as a subprocess
│   │   ├── visualize.py          as supplied (flat in this folder: there is no vendor/)
│   │   ├── map_manager.py        as supplied
│   │   ├── sources/
│   │   │   ├── base.py           fan-out, backpressure, thread safe latest frame
│   │   │   ├── file_source.py    mp4 playback paced to real time
│   │   │   └── remote_source.py  Pi websocket client + clock sync
│   │   ├── base.py, file_source.py, remote_source.py   older copies; only sources/ is imported
│   │   ├── consumer.py           a copy of the example consumer (compose's `consumer` builds services/hub-consumer/)
│   │   ├── templates/dashboard.html
│   │   ├── static/{style.css,app.js}
│   │   └── tests/                test_edge.py, test_tiles.py, test_orientation.py, test_dashboard.sh
│   ├── camera-node/
│   │   ├── pi_camera_node.py     the code that runs on the Raspberry Pi
│   │   └── Dockerfile, requirements.txt, build_pi.sh, build_for_pi.sh, camera.json, pose_mock_{1,2}.json
│   └── hub-consumer/consumer.py  example downstream container
└── tests/integration/        integration_test.sh, test_reconnect.py
```

## Notes on the design

**Why the cameras live on an asyncio loop and Flask runs in a thread.** Video
sources are I/O bound and there can be many; asyncio handles that well. Flask is
the wrong tool for fan-out but the right one for a dashboard. So the loop owns
the cameras, Flask only reads a thread safe latest-frame slot, and anything that
mutates the registry is bounced onto the loop with `run_coroutine_threadsafe`.

**Why frames are one binary message.** Sending a JSON header and then the JPEG
as two messages is simpler to write and breaks as soon as two cameras interleave
on one socket.

**Why the mp4 sources are paced.** Decoding as fast as possible would be easy,
but then `ts` would be meaningless and a consumer testing against recordings
would see behaviour it never sees in production.

**Why the map renderer has a fallback.** Headless VTK depends on the GL stack in
the image. A dashboard that shows an error where the map should be is worse than
one that shows a flat but correct picture.

## Using your own project code

The hub prefers your classes wherever they exist:

* `services/camera-hub/visualize.py` and `services/camera-hub/map_manager.py`
  (flat in the hub folder; there is no `vendor/` folder) are your files. Keep
  them in sync by copying over them; the only local change is the tolerant
  `Scene`/`Camera` import at the top of `visualize.py`.
* `scene_model.py` is only a stand in. Mount your project so `src.scene` and
  `src.camera` are importable and `build_scene()` uses them instead — it tries
  `Scene.from_dict`, `Scene.from_json`, then the keyword constructor, and logs
  which path it took. If none fit, it says so and falls back rather than
  guessing silently.

To mount the real project with compose (in the root `compose.yaml`, where this line
is already present, commented out):

```yaml
  hub:
    volumes:
      - ./infra/cameras:/data/cameras:ro
      - hub-state:/data/state
      - ./research/detection_service/src:/app/src:ro     # uncomment this
```

## Verified

Everything below was run against the code as it stands, after the move to
scenes. The suites that are in this repository live in `services/camera-hub/tests/`
(`test_edge.py`, `test_tiles.py`, `test_orientation.py`, `test_dashboard.sh`) and
`tests/integration/` (`integration_test.sh`, `test_reconnect.py`) — see `tests/README.md`
(not in this repository).

**Scene workflow — `tests/test_scenes.sh` (not in this repository).** Legacy descriptors imported as
scenes; a scene created from a drawn square (2239 m cube, origin at the square's
centre); its descriptor coming back in the project's own format; cameras placed
with real poses and correct derived geometry (70° horizontal → 43° vertical,
50° → 29°); an mp4 camera added to a drawn scene; GeoJSON carrying scenes,
cameras and FOV cones; all three map views; and the whole layout surviving a
restart with poses, URLs and colours intact.

**Synchronised restart.** Four mp4 feeds restarted together landed on
`media_pts` 2.800 s each — **0 ms spread**.

**Pose polling — `tests/test_pose.py` (not in this repository), 10/10.** A node's pose adopted on
connect and badged as coming from the node; a re-aim written to the node's
config file picked up within a poll with no restart; the map cone and aim point
following it; and an unchanged pose left alone rather than rewritten every poll.

**Edge cases — `services/camera-hub/tests/test_edge.py`, 20/20.** Removing a camera mid-stream stops
it and notifies subscribers; a `"*"` subscriber picks up cameras added later;
two consumers on one camera stay independent, one throttled and one not;
malformed JSON, unknown ops, duplicate ids, a missing mp4 and an unreachable
node all produce clean errors and leave the session usable.

**Reconnection — `tests/integration/test_reconnect.py`, 12/12.** Killing a node mid-stream:
the source goes to `reconnecting`, keeps the camera registered, invents no
frames, records the error and counts retries. On restart it reconnects unaided,
re-measures the clock, and returns to `sensor_corrected` timestamps.

**Tiles and rendering — `services/camera-hub/tests/test_tiles.py`, 12/12.** Against a local tile
server: 25 tiles fetched, stitched and textured; the hub identifies itself in
the User-Agent; a second render served entirely from the disk cache with zero
network hits; 8 concurrent renders from 8 threads all producing valid PNGs;
offline mode still yielding a picture and making no requests. Tile fetching is
deliberately **serialised** behind a lock rather than parallel, to stay within
the OSM usage policy.

**Orientation — `services/camera-hub/tests/test_orientation.py`.** North ends up at the top of a
top-down render, checked with a red-north/blue-south probe raster. VTK's texture
origin is bottom left while the mosaic's first row is the northern edge, so a
mirrored basemap would leave the geometry right and the map underneath wrong.

**End to end.** Three mp4 cameras and one live node in one scene, a consumer
receiving all four at a median end-to-end lag of 3–6 ms, clock offset to the
node measured at 65 µs, and the node's own pose (bearing 135°, elevation 20°,
FOV 72°, position 300/-200/6) adopted automatically.

**Console**, in a headless browser: scene tree rendering, feeds grouped by
scene, telemetry websocket connected, scene and camera dialogs opening and
switching between live and mp4 modes, every control working, no console errors,
no horizontal overflow down to 420 px.

**Names and node descriptors — `tests/test_dup_desc.py` (not in this repository), 12/12.** The same name
in two scenes accepted with distinct uids; a duplicate inside one scene refused;
resolution by uid, by unambiguous name, and a refusal to guess on an ambiguous
one; both survive a restart with stable uids. A node reporting the project's own
descriptor placed correctly in its scene's frame (254, 134 m against 253, 133
expected) with `center` read as the aim point.

**Console — `tests/test_ui.py` (not in this repository), 10/10.** Inline scene actions opening and
surviving a state poll; pause taking effect and **still paused after two polls**,
which the old rebuild-everything render broke after a few seconds; resume;
feed cards persisting rather than being torn down each poll; scenes framed in
their own colour.

**Not exercised:** the public OSM tile server, which the sandbox this was built
in blocks — tile fetching was proven against a local server speaking the same
protocol, identical bar the hostname, but the first render against the real
thing is worth watching, and `OSM_USER_AGENT` should be set first. Also
untested: a real Raspberry Pi with a CSI camera (the `picamera2` backend is
written to the documented API but ran here only through the USB and file
backends), and the drag-to-draw interaction itself, since Leaflet cannot load in
the sandbox — the scene it produces was tested through the same API the drag
calls, and the typed-coordinates path was exercised in the browser.
