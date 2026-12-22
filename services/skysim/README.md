# skysim: simulated sky cameras

> Lives in `services/skysim/`; the file paths and Python commands below are relative to that folder. Docker commands run from the repository root, against `compose.yaml` (service `skysim`, profile `sim`).

Stands in for the real camera nodes. It reads a scene exported by the hub (for example `scenes/scene-1.json`), renders what every camera would see in a 3-D world (ground, sky with an azimuth/elevation grid, landmarks, flying objects), and serves each camera on the websocket port of its `url` with **exactly the protocol of `pi_camera_node.py`**. A web viewer shows the whole scene from outside.

## Quick start

```bash
docker compose --profile sim up --build skysim
```

* Cameras: `ws://127.0.0.1:6000` to `6003`, the ports from the scene's `url`s. Point the hub at the same scene as usual. A hub in the same compose project (the `hub` service) reaches the cameras as `ws://skysim:6000` to `6003`, while the scene file's `ws://127.0.0.1:600x` URLs only work for a hub running on the host (skysim itself only uses the port of each `url`, see `skysim/scene.py`).
* Viewer: http://localhost:8090
* Settings: `config/sim_config.yaml`, every key commented. In live mode, saving the file applies the `image` and `objects` sections immediately; other sections need `docker compose --profile sim restart skysim`.
* Another scene: drop it into `scenes/` and set `scene:` in the config.

Without Docker (Linux, Python 3.10+): `pip install -r requirements.txt`, then `python -m skysim --config config/sim_config.yaml`.

## Scenarios: live or recorded

A scenario is a short file in `config/scenarios/`. It holds the keys that differ from `sim_config.yaml`, and its name is the file name. `mode` says where its images come from:

* `live`: every image is rendered when it is due. The viewer shows the scene in 3-D, and `image` / `objects` can be edited while it runs.
* `recorded`: the images are played, in a loop, from a video of the scenario. The video is generated the first time (28 s for 60 s of four cameras) and again when something that shows in the images has changed. The renderer runs in a process of its own that ends with the video. Playing takes under 2 % of a core and 45 MB, instead of 2 to 3 cores and 1 GB.

To the hub they are the same cameras: same protocol, same images (the live renderer makes the video), same `k / fps` time grid, stamped with the current time.

| to | |
|---|---|
| choose a scenario | the list on the viewer page, `--scenario <name>`, or `SKYSIM_SCENARIO=<name>` (Compose passes it on) |
| see them all | `python -m skysim --list` |
| add one | a new file in `config/scenarios/`; start from one of those there |
| run it in the other mode | `--mode live` / `--mode recorded`, or `SKYSIM_MODE` |
| prepare or redo a video | `python -m skysim.recorder --scenario <name>` (`--force`: even if it is up to date) |

The videos are in `output/recordings/<name>/`, one Motion JPEG AVI per camera, which VLC and ffmpeg open, with the ground truth next to it (`skysim/recording.py` describes the files). Step by step, with the Docker commands: [Simulation scenarios](../../docs/running/simulation-scenarios.md).

## What the hub receives

The same messages as `pi_camera_node.py`: the `hello` on connect (camera id, device clock, fps, quality, format, reported config), then `hello`, `time_sync` (`t1`, `t2`, `t3`, `monotonic`), `set` (quality clamped to 10..95), `get_config` and `ping`. Frames are a 4-byte big-endian header length, the compact JSON header (`camera_id`, `seq`, `ts`, `ts_source`, `ts_error`, `width`, `height`, `channels`, `format`, `extra`, `payload_bytes`, `frame_bytes`) and the JPEG/PNG/raw payload. Each client has a 2-frame queue that drops the oldest frame.

* **Reported vs. true pose.** A camera always reports the scene's GPS, azimuth, elevation and fov. The image is rendered from its *true* pose: with `cameras.gps_error_m: r` the camera stands on a circle of radius `r` around the GPS point at a random (seeded) bearing. `0` means exactly at the GPS point. There are similar settings for altitude, azimuth, elevation and roll errors, plus per-camera overrides.
* **Time.** Every frame is rendered for its exact capture instant `ts`, and all cameras share the same `k / fps` grid (`synchronized: true`). If the machine can't keep up, frames are dropped. A frame is never stamped late. `clock_offset_ms` and `timestamp_jitter_ms` let you exercise the hub's clock sync.
* **fps / quality** come from the config. With `hub_can_override: true`, the hub's `hello`/`set` values are obeyed, as on the real node. In recorded mode they never are, since the images already exist.
* **In recorded mode** the header also says where the frame is in the video: `media_pts` in seconds, and `extra.loop`, how many times the video has started over.

## Accuracy

Conventions: local metres are east/north/up from the scene origin, converted with exact WGS84 (geodetic → ECEF → ENU, including Earth curvature). Azimuth is clockwise from north, elevation is above the camera's own horizon, `fov_degrees` is horizontal (`cameras.fov_axis`), and altitudes are ellipsoidal. The ground sits 2 m below cameras at altitude 0.

`python tools/check_accuracy.py --save output/accuracy` renders test targets with the simulator's own code and compares them to the ideal pinhole model:

| camera | spheres vs. projection (max / rms) | sky grid vs. true az/el (max / rms) | depth buffer |
|---|---|---|---|
| NE | 0.135 / 0.076 px | 0.078 / 0.053 px | ≤ 1.8 m |
| NW | 0.102 / 0.053 px | 0.122 / 0.046 px | ≤ 1.7 m |
| SE | 0.186 / 0.092 px | 0.182 / 0.071 px | ≤ 2.4 m |
| SW | 0.113 / 0.054 px | 0.093 / 0.045 px | ≤ 2.1 m |

The residual is raster quantization of the test targets. Objects smaller than `image.min_mesh_px` (default 6 px) are drawn as exact sub-pixel footprints at their projected centre; larger ones are real 3-D meshes.

**Check the hub's GPS → metres conversion.** For this scene, a spherical flat-earth formula (R = 6371 km) misplaces the cameras by 6 to 9 m east–west compared with exact WGS84. Using local ellipsoid radii brings it down to 1 to 1.3 m. The tool prints the table for any scene.

## Viewer and HTTP endpoints

The page (port 8090) shows a live 3-D view you can orbit, pan and zoom, with fields of view, trails, sight lines (which camera sees which object) and labels. There are presets for overview, top-down, looking through any camera and following any object. It also has a live tile per camera with ground-truth rings, the objects' exact positions (local metres, GPS, which cameras see them and at which pixel), and camera statistics. In recorded mode there is no renderer to draw the 3-D view: the page shows the images of the camera you choose instead, with the objects' names.

| endpoint | |
|---|---|
| `/api/scene`, `/api/state` | static scene (reported and true poses) and live ground truth, JSON |
| `/api/overview.jpg?mode=&camera=&object=&az=&el=&dist=&fov=&target=x,y,z` | one overview image |
| `/camera/<id>.jpg`, `/camera/<id>.mjpg` | full-resolution frame / stream, as the hub gets it |
| `/camera/<id>/preview.mjpg` | small stream with truth rings |
| `POST /api/respawn` | new random objects |
| `/api/scenarios`, `POST /api/scenario {"name": "swarm"}` | the scenarios there are; restart the simulator on one of them |

In recorded mode, `/api/overview.jpg`, `preview.mjpg` and `/api/respawn` answer 409. `/api/state` answers 503 until the video exists.

## Ground truth

Set `truth.log_file: /app/output/truth.jsonl` to write one line per frame sent to a hub:

```json
{"camera_id":"NE","seq":34,"ts":1790370000.4,"t_capture":1790370000.4,"t_sim":28.1,
 "objects":[{"id":"O1","u":850.21,"v":513.02,"depth":3569.1,"diameter_px":3.07,"in_image":true,
             "drawn":"splat","occluded":false,"enu":[-315.2,662.0,1543.1],"lla":[47.894794,2.160605,1543.3]}]}
```

`u`, `v` are pixel coordinates with (0, 0) at the top-left corner of the top-left pixel, so the first pixel's centre is (0.5, 0.5).

## Tools

* `tools/hub_probe.py --scene scenes/scene-1.json --seconds 5 --truth output/truth.jsonl --out output/probe`: connects like the hub (handshake, clock sync, `get_config`, frames). It checks every header, measures fps and latency, and saves frames, a contact sheet and zoomed crops with the truth position marked. It also works against real nodes.
* `tools/check_accuracy.py`: the accuracy check above.

* `tests/test_scenarios.py`: the scenarios and the recorded mode, offline (its first lines say how to run it).

## Performance

This is about live mode, and about making a video. Playing one costs next to nothing.

Rendering runs on the CPU (Mesa llvmpipe through EGL), so no GPU or display is needed. Mesa uses all cores (`LP_NUM_THREADS` limits it) and noise and encoding run in one thread per camera. In the 1-CPU test sandbox, with a hub on all four cameras, each camera delivered 3.75 to 5 fps of its 15, dropped on the time grid. A multi-core machine gets much closer to the configured rate. With an NVIDIA GPU, run the container with the NVIDIA runtime and VTK's EGL window uses the GPU.
