---
type: runbook
status: current
confidence: verified
updated: 2026-12-21
---
# Simulation scenarios: choose, add, record

What [skysim](../services/skysim.md) simulates is a **scenario**: one short YAML file in `services/skysim/config/scenarios/`. It holds only what differs from `services/skysim/config/sim_config.yaml`, and says in which **mode** it runs:

| Mode | Where the images come from | CPU, hub connected | Memory | Use it to |
|---|---|---|---|---|
| `live` | rendered when they are due | about 2 cores, 3 with the viewer page open | 1 GB | change the objects while it runs, fly around the scene in 3-D |
| `recorded` | a video of the scenario, played in a loop | under 2 % of one core | 45 MB | repeat the same flight exactly, leave the machine to the hub and the detector |

The hub and the detector see no difference: same ports, same protocol, same images, stamped with the current time. In recorded mode the renderer is not even loaded. It runs once, in a separate process, to make the video, and everything it used is given back when that process ends.

Scenarios in the repository:

| Name | Mode | What flies |
|---|---|---|
| `default` | live | `sim_config.yaml` as it is |
| `three-drones` | recorded | three 12 m drones wandering where at least two cameras see them |
| `crossing-planes` | recorded | two planes that cross over the centre after 30 s, one 400 m above the other |
| `swarm` | recorded | twelve drones close together over the centre |
| `empty-sky` | recorded | nothing: whatever the detector reports is a false alarm |

## Choose a scenario

**On the viewer page**, http://localhost:8090: pick it in the **Scenario** list. The simulator restarts on it. The choice lasts until the container is restarted.

**When starting skysim**:

```bash
SKYSIM_SCENARIO=swarm docker compose --profile sim up -d skysim
```

To keep it for every start, put `SKYSIM_SCENARIO=swarm` in `.env`. Without either, `default` runs.

**From a terminal, while it runs**:

```bash
curl -s localhost:8090/api/scenarios                                       # what there is
curl -s -X POST localhost:8090/api/scenario -d '{"name": "swarm"}'         # same as the page
```

`SKYSIM_MODE=live` or `SKYSIM_MODE=recorded` runs any scenario in that mode, whatever its file says.

How long a switch takes until the hub has images again: about 1.5 s to a video that exists, 7 s to a live scenario, 30 s if a 60 s video has to be made first.

## Add a scenario

1. Create `services/skysim/config/scenarios/<name>.yaml`. The file name is the name of the scenario. Example:

   ```yaml
   description: A drone hovers at 1500 m while a plane passes 300 m above it
   mode: recorded
   recording: {duration_s: 60}

   objects:
     count: 0                          # nothing random: only the two below
     custom:
       - id: H1
         shape: drone
         size_m: 12
         speed_mps: 0                  # hovers
         start_enu: [0, 0, 1500]       # metres east, north, up from the scene origin
       - id: P1
         shape: plane
         size_m: 30
         speed_mps: 60
         trajectory: straight
         start_enu: [-1800, 0, 1800]   # over the centre after 30 s
         heading_deg: 90               # eastwards
   ```

2. Check that it is read correctly. A mistake is reported with the name of the wrong key:

   ```bash
   docker compose --profile sim run --rm skysim python -m skysim --list
   ```

3. Pick it on the page. The list is read again each time the page gets the focus, so nothing has to be restarted. A file with a mistake is listed as "has an error", and picking it leaves the running simulation alone.

### What a scenario can change

Every key of `sim_config.yaml`, where each one is explained. The most useful ones:

| To get | Keys |
|---|---|
| more, bigger, faster random objects | `objects.count`, `objects.shape` (`drone`, `plane`, `sphere`, `box`), `objects.size_m` and `objects.speed_mps` (a number, or `[min, max]` to draw one per object) |
| another way of flying | `objects.trajectory`: `wander` (from one random point to the next), `straight`, `circle` |
| another place to fly | `objects.zone`: `coverage` (seen by `min_cameras`), `scene`, or `box` with `box_center` and `box_size` |
| an object on a course you decide | `objects.custom`, as above. For `circle`, `start_enu` is the centre and `circle_radius_m` the radius |
| another draw of the same thing | `seed` |
| worse images | `image.noise_sigma`, `image.blur_sigma_px`, `image.salt_pepper`, `image.brightness_flicker` |
| cameras that are not quite where they say | `cameras.gps_error_m`, `cameras.azimuth_error_deg`, `cameras.elevation_error_deg`, … |
| another frame rate or quality, for all or for one camera | `cameras.fps`, `cameras.jpeg_quality`, `cameras.overrides` |
| a longer video | `recording.duration_s` |
| another site | `scene`. The hub must have the same one, see [Simulation](simulation.md#change-the-scene) |

Where to place an object in `simu-11`, computed from the cameras' true poses and fields of view: between 1400 and 2500 m, a 3 × 3 km square around the centre is entirely seen by two cameras, and 88 to 99 % of it by three. All four see the point above the centre between 1000 and 1260 m only. Below 600 m most of the square is seen by one camera or none.

Limits:

- An object wanders, flies straight or circles. It cannot follow a list of points, or appear and disappear at a given time.
- An object of `objects.custom` that flies straight goes back to its `start_enu` once it is 200 m outside the zone. Make `objects.zone` bigger if that comes too early.
- A video needs a fixed `seed`, a `cameras.fps` above 0 and images in `jpeg` or `png`. The scenario is refused otherwise.

## The videos

A recorded scenario makes its video the first time it runs: 28 s for 60 s of four cameras at 5 fps on the development machine (16 cores, `LP_NUM_THREADS=4`). The page shows how far it is. The video is then used again until something that shows in the images changes: objects, seed, world, image settings, camera poses, frame rate or quality, duration, scene file, or the code that draws. The log says what changed.

If a file is edited while its video plays, the page tells what no longer matches and offers **Generate the new video**. Restarting skysim does the same.

Make one in advance, without disturbing the simulator that runs:

```bash
docker compose --profile sim run --rm skysim python -m skysim.recorder --scenario swarm          # if it is needed
docker compose --profile sim run --rm skysim python -m skysim.recorder --scenario swarm --force  # in any case
```

They are in `services/skysim/output/recordings/<name>/` (git-ignored), about 77 MB a minute with the default settings:

| File | Content |
|---|---|
| `<camera>.avi` | the images of one camera, exactly as the hub gets them. VLC, mpv and ffmpeg open it |
| `<camera>.truth.jsonl` | where every object is in every image, in the format of the [truth log](../../services/skysim/README.md#ground-truth) |
| `objects.jsonl` | where every object is in the world, at every instant |
| `recording.json` | what was recorded; compared with the scenario at every start |

The container writes them as root. To see their size and delete one:

```bash
du -sh services/skysim/output/recordings/*
docker compose --profile sim run --rm skysim rm -r output/recordings/swarm
```

## Things to know in recorded mode

- **The video loops.** At the end, the objects jump back to where they started. In the header of a frame, `media_pts` is its position in the video and `extra.loop` counts the loops ([Camera frame envelope](../contracts/camera-frame-envelope.md)). There is no jump if every object circles a whole number of times: 2π × radius / speed must divide the duration.
- The page shows the cameras' own images, with the names of the objects. The 3-D view, the trails and **Respawn objects** need the renderer, so they only exist in live mode.
- What is not in the images can change without a new video: `truth.log_file`, `cameras.clock_offset_ms`, `cameras.timestamp_jitter_ms`, `network`, `description`.
- The hub cannot change the frame rate or the quality, even with `cameras.hub_can_override: true`.
- While a video is being made, the cameras accept the hub's connection and send nothing yet. The container's health is `starting`, then `unhealthy` if that takes more than two and a half minutes. Nothing depends on it, and it turns `healthy` when the video plays.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| The container restarts again and again | Wrong scenario name, a mistake in its file, or a video that cannot be written (full disk) | `docker compose --profile sim logs --tail 20 skysim` names the cause |
| A scenario ignores its `mode` | `SKYSIM_MODE` is set | Remove it from the shell or from `.env`, then `up -d skysim` |
| The scenario is back to `default` after a restart | A choice made on the page is not kept | Set `SKYSIM_SCENARIO` in `.env` |
| The page has no **Scenario** list | The image is older than this feature | `docker compose --profile sim up -d --build skysim` |
| The hub's cameras stay "reconnecting" for some seconds after skysim was stopped for long | The hub waits up to 30 s between two attempts | Wait |

## Verification

Run on 2026-12-21, on the development machine:

- `services/skysim/tests/test_scenarios.py`: 12/12 passed ([Testing](../operations/testing.md)). The example above was recorded and played as written here.
- In an isolated copy of the whole stack (`tests/smoke/compose-smoke.sh`, 30/30), skysim was switched between live and recorded scenarios while the hub and the detector ran. The hub got images again after 1.4 s (existing video), 7.5 s (live) and 33 s (new video). The detector reported nothing in `empty-sky` for 40 s. In `crossing-planes` it reported about 10 detections a second and in `three-drones` about 15: every object, at each of its 5 ticks a second.
- Every command of this note was run in the isolated copy or a throw-away container, not on the real host ports.

Related: [Simulation](simulation.md) · [skysim](../services/skysim.md) · [skysim viewer API](../contracts/skysim-viewer-api.md)
