# CUSTODES

Ground cameras watch a GPS-anchored cube of airspace (a *scene*). A hub collects their frames with
precise real-life timestamps, a detector fuses the cameras' motion into 3-D voxels, and a web
dashboard shows scenes, cameras, live streams and detections on a map.

## Layout

| Path | What |
|---|---|
| `services/camera-hub/` | scenes, cameras, timestamped frame distribution — console/REST `:8080`, WebSocket API `:8765` |
| `services/camera-node/` | Raspberry Pi camera node (or an mp4 mock) — WebSocket `:8000` |
| `services/dashboard/` | deck.gl map, hub import, live voxels — `:5000` |
| `services/detector/` | multi-camera motion → ray → voxel detection (listens on nothing) |
| `services/skysim/` | simulated sky cameras + ground-truth viewer — `:6000-6003`, `:8090` |
| `services/hub-consumer/` | example client of the hub (saves timestamped frames) |
| `infra/` | camera descriptors and sample videos (`infra/cameras/`), the isolated-run compose overlay |
| `tests/` | cross-service tests (`integration/`, `smoke/`) |
| `tools/yolo-viewer/` | developer viewer for one camera node |
| `research/` | geometry library, notebooks, demos (not services) |
| `scripts/` | repository helpers |
| `archive/` | delivery archives kept for reference |
| `docs/` | the project knowledge vault (Obsidian) — start at `docs/00-home.md` |

## Run it

```bash
docker compose up --build                  # hub + 2 mock camera nodes + dashboard + detector
docker compose --profile sim up --build    # ... plus skysim (simulated cameras)
```

Then open the dashboard at http://localhost:5000 and the hub console at http://localhost:8080.

What skysim simulates is a scenario, rendered live or played from a video. Choose one in the list on
http://localhost:8090 or with `SKYSIM_SCENARIO=<name>`; how to add one: `docs/running/simulation-scenarios.md`.

One service: `docker compose up --build <service>` (with the services it depends on) or
`docker compose up --no-deps <service>` (alone). Development overlay:
`docker compose -f compose.yaml -f compose.dev.yaml up`. Settings: copy `.env.example` to `.env`.

Every scenario (full stack, simulator, physical Pi, hybrid native/Docker, detector demo, tests, debugging)
is described in `docs/operations/startup-scenarios.md`; the Docker command reference is
`docs/operations/docker-commands.md`.
