---
type: runbook
status: current
confidence: inferred
---
# Scenario: full stack with mock cameras

Hub, dashboard and detector, fed by two stand-ins for Raspberry Pi camera nodes (`pi-mock-1`, `pi-mock-2`), each streaming an mp4 from `infra/cameras/source_mp4/`. This is the default set of services in `compose.yaml` (no profile).

## Start

```bash
docker compose up -d --build
```

Starts `hub`, `pi-mock-1`, `pi-mock-2`, `dashboard`, `detector`. Add the example consumer, which writes frames to `services/hub-consumer/captured/`:

```bash
docker compose --profile demo up -d --build
```

## Register the mock cameras with the hub

The mock nodes are **not** in the committed descriptor (`infra/cameras/cameras.json` holds only the mp4 cameras `zenith` and `north_east`), so the hub only knows them if you add them, or if the hub's state volume already has them. List the scenes, then add each node as a remote camera:

```bash
curl -s localhost:8080/api/scenes                        # note a scene_id
SCENE=<scene_id>
for n in 1 2; do
  curl -s -X POST localhost:8080/api/scenes/$SCENE/cameras -H 'Content-Type: application/json' \
       -d "{\"camera_id\":\"pi_mock_$n\",\"kind\":\"remote\",\"url\":\"ws://pi-mock-$n:8000\"}"
done
```

Use the **service names** with hyphens (`pi-mock-1`) in the URL. The camera ids use underscores (`pi_mock_1`). The node reports its pose from `services/camera-node/pose_mock_<n>.json`, and edits to that file reach the hub while it runs.

## Check

```bash
docker compose ps
curl -s localhost:8080/api/health
docker compose logs --tail 30 detector     # connected to ws://hub:8765 and http://dashboard:5000
```

Open http://localhost:8080 (hub console) and http://localhost:5000 (dashboard).

## Stop

```bash
docker compose --profile '*' stop          # or: down (never -v)
```

## Verification

- Services, mounts and the camera URLs come from `compose.yaml`. The camera-add body follows `SceneStore.add_camera` in `services/camera-hub/store.py`.
- The isolated smoke test added `ws://pi-mock-1:8000` over REST and received frames from it. It was not run on host ports. See [Isolated copy](isolated-copy.md).

Related: [Running index](README.md) · [Camera node](../services/camera-node.md) · [Camera hub](../services/camera-hub.md)
