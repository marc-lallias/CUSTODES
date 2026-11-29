---
type: runbook
status: current
confidence: inferred
---
# Scenario: hybrid, Docker + native

Some services run in Compose and others natively on the host (`python app.py`, `run.sh`), for example to debug one service in an IDE.

## Address rules

- **Container → native service on the host:** `host.docker.internal` (declared with `extra_hosts: host-gateway` on `dashboard` and `detector`). Never `localhost`: inside a container, that is the container itself.
- **Native process → container:** `localhost` and the published port (`ws://localhost:8765` for the hub).

## Detector in Docker, hub and dashboard native

```bash
HUB_URL=ws://host.docker.internal:8765 DASHBOARD_URL=http://host.docker.internal:5000 \
    docker compose up -d --no-deps detector
```

`--no-deps` stops Compose from also starting a hub container. The same two lines can live in `.env` (see `.env.example`).

## Dashboard in Docker, hub native

```bash
HUB_WS_URL=ws://host.docker.internal:8765 HUB_HTTP_URL=http://host.docker.internal:8080 \
    docker compose up -d --no-deps dashboard
```

## Hub (or others) in Docker, one service native

Start the containers, then run the native one against the published ports:

```bash
docker compose up -d hub
cd services/detector && python -m detector --config config.yaml       # defaults: ws://localhost:8765, http://localhost:5000
cd services/dashboard && python app.py                                 # defaults: ws://localhost:8765, http://localhost:8080
```

## Native skysim with a native hub

```bash
cd services/skysim && python -m skysim --config config/sim_config.yaml      # uses scenes/scene-1.json (ws://127.0.0.1:600x)
cd services/camera-hub && ./run.sh                                            # see the legacy-state guard in Local development
```

A native hub reads `../../infra/cameras`, so it also imports `skysim-scene.json`, whose `ws://skysim:600x` URLs do **not** resolve on the host. With a native hub, use the cameras from `scene-1.json` instead (or change their URL with `PATCH /api/cameras/<camera_id>`). *Inferred, not run.*

Port clashes: a native service cannot use a port that a container already publishes (8080, 8765, 5000, 6000-6003, 8090). Stop that container first.

## Verification

- The `HUB_URL`/`DASHBOARD_URL` overrides resolve in `docker compose config detector`. The hybrid runs themselves were **not** done.

Related: [Running index](README.md) · [Local development](../operations/local-development.md)
