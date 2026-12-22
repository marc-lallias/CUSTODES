---
type: index
status: current
confidence: inferred
---
# Running CUSTODES

Copy-paste terminal commands, one note per way of running the system. Run every command from the **repository root** unless the note says otherwise. All the stacks come from the root `compose.yaml` (Compose project `custodes`).

> Confidence is `inferred`: the commands follow `compose.yaml` and passed in the isolated smoke test (`tests/smoke/compose-smoke.sh`, 30/30 on 2026-12-21). They have **not** been run on the real host ports with the real `camera-hub_hub-state` volume. Each note gives its own verification status.

## Pick a scenario

| I want to… | Scenario | Main command |
|---|---|---|
| Run everything with two mp4-backed fake Pi cameras | [Full stack with mock cameras](full-stack-mock-cameras.md) | `docker compose up -d --build` |
| Run hub + dashboard + detector against **simulated sky cameras**, sharing one scene | [Simulation](simulation.md) | `docker compose --profile sim up -d --build hub dashboard detector skysim` |
| Choose, add or record **what the simulation shows** (live, or from a video that costs almost no CPU) | [Simulation scenarios](simulation-scenarios.md) | `SKYSIM_SCENARIO=swarm docker compose --profile sim up -d skysim` |
| Try only the detector, no cameras and no real hub | [Detector demo](detector-demo.md) | `docker compose --profile detector-demo up -d --build detector-demo` |
| Edit dashboard code with live source mounts and debug logs | [Development overlay](development-overlay.md) | `docker compose -f compose.yaml -f compose.dev.yaml up -d --build` |
| Test a copy without touching the running stack or its data | [Isolated copy and smoke test](isolated-copy.md) | `tests/smoke/compose-smoke.sh` |
| Run one service in Docker and the others natively (or the reverse) | [Hybrid: Docker + native](hybrid-native.md) | `docker compose up -d --no-deps detector` |
| Connect a real Raspberry Pi camera | [Real Raspberry Pi camera](raspberry-pi.md) | `POST /api/scenes/<scene_id>/cameras` |
| Start the node program on a Pi and connect it to the hub/dashboard, step by step | [Running a camera node](camera-node.md) | `python pi_camera_node.py --port 8000 ...` |
| Save camera frames to disk with the example consumer | add `--profile demo` to any Compose scenario | `docker compose --profile demo up -d consumer` |

## Before the first run: old containers (one time)

Two containers from before the 2026-11 reorganization may still be running. Check:

```bash
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E '^(skysim|detection-service-detector-1)'
```

If they are listed, stop them before starting the root project. This stops a running service, so it is the owner's call:

```bash
docker compose -p skysim down               # WITHOUT -v. `stop` is not enough: a stopped
                                            # container still owns the name "skysim"
docker compose -p detection-service stop    # the old detector; otherwise two detectors run
```

Details: [Docker commands, old projects](../operations/docker-commands.md#old-projects-that-are-still-running-no-compose-file).

## Commands every scenario shares

```bash
docker compose --profile '*' ps                     # what runs, with health
docker compose logs -f hub detector                 # follow logs (any service names)
docker compose up -d --force-recreate detector      # after editing services/detector/config.yaml
docker compose up -d --build hub                    # after changing a service's code (code is baked into the image)
docker compose --profile '*' stop                   # stop everything, keep containers and data
docker compose --profile '*' down                   # remove containers + network, KEEP data
```

**Never** add `-v` to `down`: it deletes the `camera-hub_hub-state` volume (every hub scene and cache). See [Docker commands, DANGER](../operations/docker-commands.md#danger-destructive-commands-only-with-the-owners-explicit-approval).

## Where to look once it runs

| What | URL | Scenario |
|---|---|---|
| Hub console + REST | http://localhost:8080 | all but the detector demo |
| Hub WebSocket API | ws://localhost:8765 | same |
| Dashboard | http://localhost:5000 | all but the detector demo |
| skysim ground-truth viewer | http://localhost:8090 | simulation |
| Mock cameras (direct) | ws://localhost:8001, ws://localhost:8002 | full stack |
| Stand-in dashboard | http://localhost:5001 | detector demo |

Inside Compose, containers reach each other by **service name** (`ws://hub:8765`, `http://dashboard:5000`, `ws://skysim:6000`), never by `localhost`.

## Related notes

- [Docker commands](../operations/docker-commands.md): the full command reference, including what was run and what was not.
- [Docker Compose architecture](../operations/docker-compose-architecture.md): services, profiles, mounts, ports.
- [Local development](../operations/local-development.md): running each service natively.
- [Startup dependencies](../architecture/startup-dependencies.md): what must be up before what.
- [Testing](../operations/testing.md): every test and how to run it.
