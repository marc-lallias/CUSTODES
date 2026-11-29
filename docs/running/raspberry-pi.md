---
type: runbook
status: current
confidence: unknown
---
# Scenario: real Raspberry Pi camera

> Not verified: no real Pi was used in any test. The steps follow the [camera node](../services/camera-node.md) note and `services/camera-node/`.

The camera-node image that runs the mocks also runs on a Pi, with `CAPTURE=picamera2` (CSI camera) or `usb`. The hub is the client: it connects out to `ws://<pi-address>:8000`.

## On the Pi

Build the image there (`services/camera-node/build_pi.sh` runs `docker build -t camera-node` for that machine's architecture; `build_for_pi.sh` cross-builds and hard-codes an ssh target, check it first). Then run it with the camera devices:

```bash
docker run -d --name camera-node --restart unless-stopped -p 8000:8000 \
    -e CAMERA_ID=pi_1 -e CAPTURE=picamera2 \
    --device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro \
    camera-node:latest
```

Natively instead: `python3 pi_camera_node.py --camera-id pi_1 --port 8000 --capture picamera2` (with `python3-picamera2` from apt).

## On the hub side

Start any Compose scenario, then add the Pi to a scene:

```bash
curl -s -X POST localhost:8080/api/scenes/<scene_id>/cameras -H 'Content-Type: application/json' \
     -d '{"camera_id":"pi_1","kind":"remote","url":"ws://<pi-address>:8000"}'
```

The hub container reaches LAN addresses through the host's NAT (Docker default, *inferred*).

Step-by-step version (native and Docker, pose file, checks, troubleshooting): [Running a camera node](camera-node.md).

Related: [Running index](README.md) · [Camera node protocol](../contracts/camera-node-protocol.md)
