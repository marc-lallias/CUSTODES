# Flying-object detection service

> Lives in `services/detector/`; the `pip` and `python` commands below run from this folder. `docker compose`
> commands run from the repository root, against `compose.yaml` (service `detector`).

Finds things that fly and places them in the 3D world, using only what the
cameras see and where the hub says the cameras are. It is `ray_voxel.cpp` made
live: **every camera adds up its changed pixels along their rays; where the
changes of several cameras pile up, there is an object.**

```
camera hub ──frames + timestamps──▶ detector ──voxel_update (Socket.IO)──▶ dashboard
   (ws)                               │
                                      └─ debug snapshots (files, off by default) ──▶ viewer/debug_viewer.py
```

## Try it without a hub or a dashboard

```bash
pip install -r requirements-dev.txt
python -m tools.demo --seconds 20             # simulated hub + stand-in dashboard + the service, with a score
python -m tools.demo --forever --debug-dir debug      # then open http://127.0.0.1:5000 and run:
python viewer/debug_viewer.py --dir debug
```

## Run it for real

```bash
pip install -r requirements.txt
python -m detector --config config.yaml --check       # says what the config means, connects to nothing
python -m detector --config config.yaml
```
or `docker compose up -d detector` (see `compose.yaml`; `docker compose --profile detector-demo up --build detector-demo`
runs it against the stand-ins `mock-hub` and `mock-dashboard`, stand-in dashboard on http://localhost:5001).
Set `hub.url` and the dashboard `url` in `config.yaml`, or `HUB_URL` / `DASHBOARD_URL`.

### Docker: after you change `config.yaml`

The service reads the file **once, at start**. In compose the file is mounted into the container, so the
container sees your edit, but a running service does not:

```bash
docker compose up -d --no-deps --force-recreate detector     # only the detector, reading the file again
docker compose logs detector | head -5                       # which file it read, and when it was saved (UTC)
docker compose run --rm --no-deps detector --check           # what the container reads; starts nothing
```

Still not what you wrote? The usual causes:

* **`HUB_URL` / `DASHBOARD_URL`.** Compose sets them (default `ws://hub:8765`, `http://dashboard:5000`: the hub
  and the dashboard on the project network), and an environment variable **wins** over a default written as
  `${HUB_URL:-...}` in the file. Write the plain
  address in `config.yaml` (`url: ws://192.168.1.10:8765`), or put the addresses in a `.env` file at the
  repository root, next to `compose.yaml` (see the root `.env.example`).
* **Another copy.** Compose mounts `./services/detector/config.yaml`, relative to the repository root that holds `compose.yaml`.
* **`docker run` instead of compose.** The image holds the copy made at build time. Mount yours
  (`-v "$PWD/config.yaml:/app/config.yaml:ro"`) or rebuild.

### Docker: "ConnectionRefusedError ... 127.0.0.1:8765"

Inside a container, `127.0.0.1` / `localhost` is **the container itself**, not your computer. A hub you can
open in the browser at `http://127.0.0.1:8080` is on your computer, so the detector must use another address:

| the hub (or dashboard) runs... | address to put in `HUB_URL` / `DASHBOARD_URL` |
|---|---|
| on this computer, outside Docker | `ws://host.docker.internal:8765` / `http://host.docker.internal:5000` |
| in this compose project (`compose.yaml`) | `ws://hub:8765` / `http://dashboard:5000` (service name, internal port) |
| in another compose project | join its network and use its service name, or publish its ports and use `host.docker.internal` |
| on another computer | its IP: `ws://192.168.1.10:8765` |

`host.docker.internal` is built in on Docker Desktop; `compose.yaml` adds it for Linux. For a hub on this computer,
put `HUB_URL=ws://host.docker.internal:8765` in the `.env` at the repository root and start only the detector:
`docker compose up -d --no-deps detector`. The hub must
listen on `0.0.0.0` (yours does by default), and if it is itself a container, port 8765 must be published.
Test from inside the detector's container, without starting the service:

```bash
docker compose run --rm --no-deps --entrypoint python detector -c "import socket; socket.create_connection(('host.docker.internal', 8765), 3); print('reachable')"
```

"Connection refused" = nothing listens at that address; a timeout = a firewall in between. The service now
prints a `hint:` line after the first refused connection when it sees `127.0.0.1` inside a container.

One service only: `docker compose up -d --no-deps detector` (without `--no-deps` compose also starts `hub`). The
stand-ins `mock-hub` and `mock-dashboard` are in the `detector-demo` profile and start only with `--profile detector-demo`.

## The config: one file, `config.yaml`

Every key is commented there. The ones that matter most:

| key | default | meaning |
|---|---|---|
| `voxel_size` | 10 m | THE knob. Bigger = forgives worse calibration and timing, coarser positions |
| `hit_threshold` | 2 | how many **cameras** must each have evidence at a voxel |
| `floor_voxels` | 2 | voxel layers above the ground never looked at (sharp to within one voxel) |
| `motion.threshold` | auto | the pixel change that counts: 1.5 × the camera's own noise, which is the C++'s 2 grey levels on its frames. A number pins it |
| `motion.background_alpha` | 0.1 | what a frame is compared with: a running average of ~1/alpha frames. 1 = the previous frame, as the C++ |
| `motion.memory_s` | 0.3 | changes are added up over this long (the C++: for ever, `.inf`) |
| `motion.sigma` | 6 | how far above its usual level a camera's added-up evidence must stand. 5 = fainter objects, some false ones |
| `motion.cap` | 5 | the most one frame may add, × the camera's noise (0 = no limit, as the C++) |
| `motion.pool` | 1 | 2 = keep the sums at half resolution: less CPU, a little less sensitive |
| `min_agreement` | 0.6 | share of the cameras that have a voxel in view that must agree (0 = off) |
| `confirm_ticks` | 2 | ticks in a row before a detection is reported (1 = at once) |
| `geodesy` | wgs84 | cameras are placed from their GPS position, exactly. `flat` = the hub's flat-earth metres as they are |
| `rays.use_hub_range` | false | false: every ray runs to the far edge of the box, as in the C++. true: stop each ray at its camera's `range_m` (see *Distance*) |
| `rays.max_range_m` | none | a hard cap on every ray, in metres |
| `realtime.sync_tolerance_s` | 0.10 | frames this close in time count as simultaneous |
| `realtime.max_frame_age_s` | 0.5 | older frames are dropped unprocessed |
| `backend` / `device` | numpy | `torch` + `cuda` to use a GPU |
| `debug.enabled` | false | write snapshots for the viewer |

A misspelt key is an error with a suggestion, not a silently ignored line.

**Coming from an earlier download:** take the new `config.yaml` (the `motion:` section changed) and rebuild
the image (`docker compose up -d --build detector`). An old file still loads: `motion.compare_frames` and
`motion.ray_block` are accepted and ignored, and a `motion.threshold` above 6 (the old default was 15) logs
a warning, because it now means "did this pixel change at all".

## How it detects: the C++ logic, live

`ray_voxel.cpp` does three things for every pair of consecutive frames of every camera: a pixel that changed
by more than 2 grey levels casts a ray; every voxel on that ray gets the change **added**; all cameras and all
frames go into one grid, and its brightest voxels are the result. Nothing is decided per pixel or per frame,
which is why it shows far planes that a detector deciding frame by frame misses. The first version of this
service was one: on the sky simulator its fixed threshold of 15 grey levels let a 12 m plane's pixels through
in 0-2 of 39 frames per camera.

The service now takes the same sum, the other way round. A voxel's value is the sum of the changes of all
pixels whose rays cross it, and those are the pixels inside the voxel's footprint in the picture. So each
camera keeps its changes added up as an image, and a voxel's value is read off that image
(`detector/motion.py`). Checked twice:

* against a literal Python transcription of the C++ loop (`tests/test_evidence.py`);
* against the real `ray_voxel` binary on simulator frames (one camera, 30 frames, 58,379 random voxels of its
  500³ grid): ratio of mean values 0.999; correlation 0.70 voxel by voxel and 0.94 over 3×3×3 voxels (a
  single C++ voxel depends on which pixel centres happen to fall in it).

The C++ needs 1.2 s per camera per frame for it (276,000 rays at 1280×720: a third of all pixels "change" from
sensor noise alone). Kept as an image it is a handful of array operations per frame.

What a live service that places objects by itself has to add:

| | C++ | here | setting |
|---|---|---|---|
| a frame is compared with | the previous frame | a running average of the last ~10 frames | `motion.background_alpha` (1 = the C++) |
| changes add up over | the whole recording | the last 0.3 s, at least 4 frames | `motion.memory_s` (`.inf` = the C++) |
| the change that counts | 2 grey levels | 1.5 × the camera's measured noise (= 2 on the C++'s frames) | `motion.threshold` |
| the most one frame adds | no limit | 5 × the camera's noise | `motion.cap` (0 = the C++) |
| which voxels are "bright" | the eye, in a viewer | at least `hit_threshold` cameras each standing `motion.sigma` above their own usual level | `motion.sigma`, `hit_threshold`, `min_agreement` |

* **Running average.** At 15 fps a plane 4 km away moves under half a pixel per frame: against the previous
  frame it shows a sliver of its contrast. Evidence at the true voxel for the simulator's 6 m aircraft: about
  4 σ per camera against the previous frame, 10-14 σ against the average.
* **0.3 s.** A recording can be summed for ever, a live sky cannot. Longer finds fainter objects and places
  moving ones further behind where they are.
* **Noise-relative threshold.** A fixed 2 suits cameras as noisy as the C++'s test frames. A quieter camera
  cast 58 false rays per tick at a still sky with it, and none with `auto`.
* **Cap.** In the C++ one bright flash paints a ray as heavily as a plane does in ten frames.
* **Several cameras.** One camera's ray is as bright along its whole length as at the object: the streaks in
  a C++ grid. A place only exists where another camera's evidence meets it.

Measured on the sky simulator (4 cameras, 1280×720 at 15 fps, in the corners of a 6.3 km box; one aircraft
3.6-4.7 km from the three cameras that see it; 75 scored ticks). `tools/skysim_check.py` repeats it on your
machine and writes the `metadata.json` to run `ray_voxel` on the same frames:

| | 12 m aircraft (2-3.4 px wide) | 6 m aircraft (1.0-1.7 px wide) |
|---|---|---|
| compared with the previous frame, as the C++ | found in 3 % of ticks, 4.5 m off | found in 0 % of ticks |
| the defaults | found in **100 %**, 3.2 m off, 0.01 false per tick | found in **95 %**, 3.7 m off, none false (a second, shorter flight rendered by the tool: 77 % of 30 ticks) |
| `motion.sigma: 5` | | 100 %, 0.25 false per tick |
| `motion.pool: 2` | | 88 % |

## Real time first

* Frames wait **compressed**; only the ones actually used are decoded.
* Each tick takes the **newest** group of frames (one per camera, within `sync_tolerance_s`
  of each other) and drops everything older. A backlog is never worked through.
* Frames older than `max_frame_age_s` are dropped.
* A camera that is merely out of step is waited for, at most `max_wait_s` (default: the sync
  tolerance), and not at all after it has missed 5 ticks in a row. One late camera does not make
  the others late (tested with a camera 350 ms behind: latency stayed under 300 ms).
* Detection runs in a worker thread; each output has its own queue that drops the oldest when
  full. A slow or absent dashboard cannot slow detection.
* The service's clock is aligned to the hub's with the hub's `ping` op, so "how old is this frame"
  is meaningful across machines.

The log prints, every 10 s, ticks/s, ms per tick, latency, and per camera how many frames were
used and why the others were dropped (stale / skipped / unmatched / overflow).

## Tolerance: what a voxel size forgives

A camera supports a voxel when the changes it has added up fall inside the voxel's footprint in its picture.
A wrong camera position, a wrong aim, or frames from slightly different instants all shift that evidence
sideways. The figure shown on the dashboard and in the viewer is **half a voxel**:

| `voxel_size` | camera position | aim at 1 km | aim at 2 km | object speed at 100 ms sync |
|---|---|---|---|---|
| 5 m | ±2.5 m | ±0.14° | ±0.07° | 25 m/s |
| 10 m | ±5 m | ±0.29° | ±0.14° | 50 m/s |
| 20 m | ±10 m | ±0.57° | ±0.29° | 100 m/s |
| 40 m | ±20 m | ±1.15° | ±0.57° | 200 m/s |

That is the limit for placing an object *well*, not a cliff for finding it. Measured with the detector on the
synthetic sky (10 m voxels, objects about 1 km away, every camera's reported position wrong by the same
amount, each in a different direction): the share of ticks in which the object found less often is found
within 3 voxels, and the median position error.

| every camera's position off by | ¼ voxel | ½ voxel | 1 voxel | 2 voxels |
|---|---|---|---|---|
| 2 cameras | 87 % (10 m) | 100 % (12 m) | 96 % (15 m) | 93 % (22 m) |
| 3 cameras | 100 % (7 m) | 100 % (7 m) | 96 % (10 m) | 89 % (22 m) |
| 4 cameras | 100 % (6 m) | 100 % (7 m) | 96 % (8 m) | 74 % (17 m) |

Objects are still found with cameras a voxel or two off, because a footprint is never narrower than three
pixels and 0.3 s of changes are added up. What is lost is where they are placed, by about as much as the
cameras are off. (The 87 % with two cameras is the ghost problem of two cameras, not the error.)
`python tools/tolerance_sweep.py` (chart in `docs/tolerance_sweep.png`) answers the stricter question the
first version depended on: do two shifted rays still share one voxel.
`python -m detector.tolerance --voxel 10 20 --range 2000` prints the first table for your numbers.

## Distance: why a far or small object is not found

Two different limits, both visible in the log and in the debug viewer.

**1. Where can anything be found at all?** Only where at least `hit_threshold` cameras have the object in
view at once. Rays run to the far edge of the box by default, as in the C++. With `rays.use_hub_range: true`
each ray stops at its camera's own `range_m`, and in a big box that can leave most of it unseen. On a 6.3 km
box with a camera in each corner and `range_m` 3.7-4.6 km (`tests/data/simu-11.json`; the centre of that box is
4.6-5.0 km from every camera, beyond every `range_m`):

| rays stop at | box seen by 2+ cameras | 3+ | all 4 |
|---|---|---|---|
| the hub's `range_m` | 5 % | 0.7 % | 0 % |
| the far edge of the box (default) | 61 % | 17 % | 2 % |

The log prints this share at start-up and warns when it is under 15 %. The viewer's `coverage` layer (key `c`)
draws it (`docs/coverage_simu11.png`). `python tools/scene_report.py your_scene.json` prints the whole
picture, before any camera is connected. Before and after: `docs/rays_before_after.png`.

**2. Is the object big enough, in pixels?** One pixel is 3.5-5 m wide at 4-5 km on a 1280 px camera, and 7-10 m
on a 640 px one (INTEGRATION.md's example, not in this repository, has 1280x720 cameras streaming 640x360 frames: check what your hub
really sends). An object covering a fraction of a pixel changes it by that fraction of its contrast. The table
in *How it detects* is the measured picture: an aircraft 1.0-1.7 px wide is found in 95 % of ticks, by the two
cameras that see it 1.5-1.7 px wide; the camera that sees it 1.0 px wide (4.7 km) never has enough evidence of
its own (about 2 σ). That size is the edge: a second flight gave 77 %. Under a pixel, or with one camera, it is not found. To reach further: full-size frames
first (`motion.decode_reduce: 1`, `motion.pool: 1`), then `motion.sigma: 5`, then a longer `motion.memory_s`.

**When a scene has ticks but no detections, the log says why** (every `log.stats_every_s` seconds): no camera
has a spot standing `motion.sigma` above its usual level (nothing moving in view, cameras still "warming", or
the object too faint); or rays were cast but never met in a voxel enough cameras agree on (outside the
overlap? wrong poses? voxels smaller than a pixel at that range?); or voxels met but never for `confirm_ticks`
ticks in a row. The same lines print each camera's measured noise and the threshold it gives.

## False detections: what is left

* **Noise.** A spot must stand out twice, as its strongest pixel and as the 3×3 pixels around it: white noise
  fools the first test, JPEG block noise the second, an object passes both (`detector/motion.py`). A still
  synthetic sky cast 0 rays in 89 ticks; on the simulator the defaults gave 0.01 false detections per tick
  with the 12 m plane and none with the 6 m one.
* **Ghosts.** With two objects in the sky, the ray to one can pass another camera's ray to the other, and two
  cameras agree on empty sky. A group that rests only on spots belonging to groups with more cameras behind
  them is dropped. Three cameras, two objects: 74 false detections in 65 ticks before, 0 after. **With two
  cameras in all a ghost cannot be told from an object** (76 in 65 ticks in the same test).
* **Flashes.** Two bright one-frame flashes per frame in every camera: 13 false detections in 65 ticks with
  `motion.cap`, more than three times as many without it.
* **`motion.sigma: 5`** found the simulator's 6 m aircraft in every tick and added 0.25 false detections per tick.

## What the dashboard receives

Exactly what `send_voxels.py` sends: Socket.IO event `voxel_update` with
`{"voxels": {"i,j,k": value}}`, value 0..1 = share of cameras agreeing, and `clear_voxels` on shutdown.

* **The dashboard has its own grid** (`CELL_M`, 10 m). Voxels are re-mapped onto it: a 20 m voxel
  is sent as the 2×2×2 dashboard cubes it covers, so any `voxel_size` lands in the right place
  and its size is visible. Set the output's `cell_m` to the dashboard's `CELL_M`.
* **The dashboard shows one scene** (`voxel_update` has no scene id): set the output's `scene`.
* **Voxel size and tolerance** are sent as a second event, `detector_info` (once per connection
  and on change): `voxel_size_m`, `tolerance.summary`, `tolerance.position_m`, per-camera aim
  tolerance in degrees and pixels, floor height, thresholds. **The real dashboard ignores it until
  it has a handler** — I did not have `socket_events.py`, so that part is yours; the stand-in
  (`tools/mock_dashboard.py`) shows one way to display it. `detection_update` (object positions, and the names of the cameras behind each)
  is available the same way; add `detections` to the output's `channels`.

Adding a channel = one function in `CHANNELS` (`detector/outputs/dashboard.py`). Adding an
output = one class (`detector/outputs/base.py`), or `type: your_module:YourClass` in the config.

## Debug viewer

In Docker the service runs as uid 10001, so the shared folder must belong to it: `mkdir -p debug && sudo chown 10001 debug` (otherwise the log says `cannot write to ... Fix: ...`).

`python viewer/debug_viewer.py --dir debug` (PyVista, `requirements-viewer.txt`). Checkboxes / keys:
rays that reach a voxel other cameras support (y), lone rays (n), voxels hit by each ray (x), hit value per
voxel (h), heat map (i), voxel size & tolerance (g), where the cameras overlap (c); z zooms to a detection, o
goes back. Each detection is labelled with its position and the cameras behind it. Only a camera's strongest
spots cast a ray: a camera can stand behind a voxel without one, through what it has added up there
(`docs/viewer_simulator_6m_closeup.png`: the simulator's 6 m aircraft at 3.9 km, one ray, two cameras;
`docs/viewer_default.png` and `docs/viewer_closeup.png`: the synthetic sky). It reads snapshot files only, so
it cannot slow the loop: with `debug.enabled: false` nothing is written and the detector does
not even keep the rays. It redraws once a second and computes the heavy layer itself, on demand.

**If it looks empty or frozen.** The viewer draws what the cameras have seen move, so a quiet sky is an empty
box (`docs/viewer_quiet_and_warming.png`: top, a quiet sky; bottom, cameras still warming up). Two things tell
quiet from frozen:

* Bottom right: `live: newest snapshot 0.4 s old` (green) means the service is still writing. `NOT UPDATING`
  (red) means it is not: the service stopped, the hub sends no frames, or the viewer looks at another folder
  than the service writes to. The terminal prints the same line, with one word per camera, every 5 s; if no line
  appears at all, the window's timer is not running.
* Top left, per camera, why it drew nothing: `warming up: N more frame(s)` (after every start a camera watches
  3/`motion.background_alpha` = 30 frames before it is believed: 2 s at 15 fps, 15 s at 2 fps),
  `quiet: strongest spot 3.1 sigma, needs 6` (nothing moving stands out: what an empty sky looks like), or its
  rays.

A far or small object is one thin line and a voxel a few pixels wide in a box several km across: press `z` to
zoom to the detection, `o` to go back.

## Files

```
detector/  config.py        the YAML -> dataclasses, strict
           hub_client.py    websocket session with the hub (INTEGRATION.md), reconnects, clock offset
           hub_source.py    frames waiting, and which go together (the real-time policy)
           camera.py        hub camera JSON -> position, axes, pixel rays
           motion.py        what each camera has seen change lately: the C++ accumulation, as an image
           raycast.py       box clipping and voxel traversal, all rays at once
           detect.py        which voxels several cameras support, ghosts, grouping, heat
           tolerance.py     what a voxel size forgives
           coverage.py      which cameras can see a point, and where their views overlap
           backend.py       NumPy / PyTorch, one small namespace
           service.py       the loop        outputs/  dashboard, jsonl, debug snapshots
           protocol.py, voxel_grid.py       yours, unmodified
viewer/debug_viewer.py     tools/  demo, simulated hub, stand-in dashboard, synthetic sky, sweeps,
                                   skysim_check.py (the service on your sky simulator's frames)
tests/                     123 tests          docs/   screenshots and measurements
```

## Tests

`python -m pytest` — 123 pass in about 2.5 min (`docs/test_results.txt`). What they establish:

* the added-up values are those of a literal transcription of the C++ loop; a slow far object is found against
  the running average and not against the previous frame; pure noise of three strengths casts no rays;
* the vectorised traversal visits **exactly** the voxels the C++ DDA visits (4,500 rays);
* the camera model agrees with the hub's documented example and with an independently written projection, and
  camera positions from GPS are exact WGS84 (the simulator's own, to the centimetre);
* a ghost where the rays to two objects cross is dropped; one-frame flashes are held down by the cap;
* `consumer.py`, unmodified, runs cleanly against the simulated hub (`docs/consumer_output.png`);
* `send_voxels.py`, unmodified, is understood by the stand-in dashboard, and the service sends the same shape;
* live end to end: objects placed within a voxel (median), no keys outside the dashboard grid;
* a lagging camera is dropped and the rest stay real time; a hub restart and a pose change are followed;
* a recorded run opens sockets to the hub and the dashboard only, and listens on nothing;
* NumPy and PyTorch (CPU) give the same detections.

**About "use consumer.py to simulate the hub":** `consumer.py` is a hub *client*, so it cannot
play the hub. The simulated hub is your real `hub_ws.py` (byte-identical, hash-checked) running on
stand-ins for `registry.py` / `store.py`, which were not shared; `consumer.py` is used to judge it.

## Measured here (1 vCPU, 2.1 GHz Xeon, no GPU)

Detection alone, per tick: **80-100 ms for four 1280×720 cameras** (the simulator's frames), 88 ms with
`motion.pool: 2`, 33 ms for four 640×360 cameras. This is slower than the first version: the sums cost
the same few image operations per camera whether or not anything flies. On this one slow core a 15 fps stream
of four HD cameras is therefore processed at about 9 ticks/s; the service stays real time by using the newest
frames and skipping the rest. On a small machine try `motion.pool: 2`, `motion.decode_reduce: 2` or
`hub.max_fps`, in that order. Live over sockets on the synthetic sky (4 cameras, 640×360 at 8 fps) the tests assert: objects found in at least 85 % of ticks, a median error under one voxel, and under 0.4 s from shutter to result.

## What differs from the C++

| C++ | here | why |
|---|---|---|
| every changed pixel casts a ray; each voxel on it gets the change added | the same sum, taken per voxel: each camera keeps its added-up changes as an image, a voxel's value is the sum over its footprint | same values (checked against the binary), without 276,000 rays per camera per frame |
| compared with the previous frame | a running average; `motion.background_alpha: 1` = the previous frame | a far plane moves under half a pixel per frame |
| all frames of a recording | the last `motion.memory_s` seconds | live |
| threshold 2 grey levels | 1.5 × the camera's measured noise (2 on the C++'s frames); a number pins it | cameras differ |
| no limit on what one frame adds | `motion.cap` | a flash is not an object |
| ±1 random noise added to every pixel | not done | camera JPEGs bring their own; it only adds fog |
| the result is the grid; a viewer shows its brightest voxels | voxels where at least `hit_threshold` cameras each stand `motion.sigma` above their usual level, ghosts dropped, grouped into detections | an object has to be placed without anyone looking |
| dense N³ grid (500 MB at N=500) | no grid: voxels are evaluated along the rays of each camera's strongest spots | memory and speed |
| one DDA loop per ray | all plane crossings of all rays at once | same voxels (tested on 4,500 rays), no Python loop |
| a ray entering through a +x/+y/+z face is discarded (`int(fx) == N`) | kept | bug in the original |
| attenuation computed but unused | not done | same as the original in effect |
| a ray goes on until it leaves the grid | same by default; `rays.use_hub_range` / `max_range_m` are options | |
| camera positions as given (flat-earth metres) | exact WGS84 from the GPS position | 4-7 m for a camera 3 km from the origin, 1-2 px at 4 km |

## Assumptions

* Camera pose: aimed along `azimuth_deg` (clockwise from north), tilted up by `elevation_deg`, no roll;
  pinhole, square pixels, no distortion; `fov_degrees` is horizontal. An optional `roll_deg` is honoured.
* A camera is placed from its `gps` position (exact WGS84; `enu` only if there is no `gps`). `geodesy: flat`
  uses the hub's `enu` as it is.
* Frame `ts` is trusted as capture time on the hub's clock.
* The dashboard builds its grid from the hub's scene with `voxel_grid.py`, as `send_voxels.py` describes.

## Not verified here

* **Docker**: no Docker in my environment. The files are written, the compose file parses, and the
  same install steps ran in a clean virtualenv, but the image was never built.
* **GPU**: none. The PyTorch backend was run on CPU only.
* **Your real dashboard and hub**: I had `hub_ws.py` but not `registry.py`, `store.py`,
  `socket_events.py`, `hub_client.py` or `hub_source.py`.
* **Real footage**: everything was measured on my synthetic sky and on your sky simulator, not on real
  cameras. Real contrast, haze, clouds and lens blur differ.
* `protocol.py`, `voxel_grid.py`, `consumer.py` and `send_voxels.py` reached me as text and were typed
  back in; please drop your originals over them. `hub_ws.py` is byte-identical.

## Limits worth knowing

* What is added up is **change**: an object that hovers fades from view within seconds, as the running average takes it in.
* A camera is believed 3/`motion.background_alpha` frames after it (re)starts: 2 s at 15 fps with the defaults.
* Positions trail a moving object by a few metres (3-4 m at 24 m/s on the simulator, about 6 m at 40 m/s on the synthetic sky).
* With two cameras in all, a ghost where the rays to two objects cross cannot be told from an object.
* The floor is sharp to within one voxel: an object just under it can light the first layer above it.
* No tracking: detections carry `seen` (ticks in a row) but no identity.
* With 10 m voxels at 2 km on a 640 px, 90° camera, the aim tolerance is ±0.14° = ±0.8 px.
* In a box several km wide the farthest rays are about 10 km long, and 10 m voxels would need every aim right to
  ±0.03°: use 20-40 m voxels there (`tools/scene_report.py` and the viewer's text show the numbers).

