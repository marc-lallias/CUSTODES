---
type: runbook
status: current
confidence: inferred
---
# Running a camera node (Raspberry Pi on the LAN)

> **Verification status:** the flags, the pose file format, the REST payload and the hub's rules below are checked against the code.
> The REST payload is the one `tests/smoke/compose-smoke.sh` uses successfully against `ws://pi-mock-1:8000`. **No real Pi was used**:
> the `picamera2`/USB capture and LAN reachability from the hub container are *inferred*.

## How a node reaches the dashboard

The node never talks to the dashboard, and it never registers itself:

```
Raspberry Pi                          Docker host
pi_camera_node.py  <── ws://<pi-ip>:8000 ──  hub (client)  ── ws://hub:8765 ──>  dashboard  ──>  browser :5000
   (server, port 8000)                       :8080 REST/console                 (MJPEG via the hub)
```

1. The node is a **WebSocket server** on port **8000** (`--port` / `PORT`).
2. The **hub is the client**. It connects to `ws://<pi-ip>:8000` once the camera has been added to a hub scene with that URL.
3. The **dashboard** gets the camera from the hub (`list` + `registry_event` on `ws://hub:8765`). The live picture goes browser → dashboard `:5000` → hub `:8080` MJPEG → node.

The only port to open on the Pi is **8000/tcp**, reachable from the Docker host.

## 1. Start the node on the Pi

Copy `services/camera-node/` to the Pi (only `pi_camera_node.py`, `requirements.txt` and a pose file are needed).

### Natively

```bash
# on the Pi, in the copied camera-node folder
sudo apt install -y python3-picamera2            # only for the CSI ribbon camera
python3 -m venv --system-site-packages .venv     # --system-site-packages: lets the venv see apt's picamera2
.venv/bin/pip install -r requirements.txt        # opencv-python-headless, numpy, websockets

.venv/bin/python pi_camera_node.py \
    --camera-id pi_roof \
    --port 8000 \
    --capture picamera2 \
    --config-file pose.json \
    --fps 15 --quality 80
```

- `--capture`: `auto` (default: tries `picamera2`, then `usb`, then `file`), `picamera2` (CSI), `usb` (V4L2 via OpenCV, `--device 0` or `/dev/videoN`), or `file` (`--file video.mp4`, for testing without a camera).
- At start the node logs the addresses to give the hub: lines `give the hub:  ws://<ip>:8000`.
- Every flag also reads an environment variable: `CAMERA_ID`, `PORT`, `CAPTURE`, `DEVICE`, `FILE`, `FPS`, `QUALITY`, `WIDTH`, `HEIGHT`, `MAX_WIDTH`, `FORMAT`, `CONFIG_FILE`, `GPS`, `ALWAYS_CAPTURE`.
- The node captures only while a client is connected, unless `--always-capture` is set.

### With Docker on the Pi

```bash
# on the Pi, in the copied camera-node folder
docker build -t camera-node .
docker run -d --name camera-node --restart unless-stopped -p 8000:8000 \
    -e CAMERA_ID=pi_roof -e CAPTURE=picamera2 \
    --device /dev/video0 --device /dev/media0 -v /run/udev:/run/udev:ro \
    -v "$PWD/pose.json:/data/camera.json:ro" \
    camera-node
```

The image reads its pose from `/data/camera.json` (`CONFIG_FILE`). For a USB camera, use `CAPTURE=usb` and `--device /dev/video0` only.
To build on the Docker host and load the image over ssh, see `services/camera-node/build_for_pi.sh`. That script hard-codes an ssh target, so check it first.

### The pose file (`--config-file`)

The node reads it again whenever it changes on disk. The hub asks for it on connect and then every 15 s (`get_config`). Same format as `services/camera-node/pose_mock_1.json`:

```json
{
  "gps_camera_position": [47.9012, 1.9034, 118.0],
  "azimuth": 215.0,
  "elevation": 25.0,
  "fov_degrees": 78.0,
  "width": 1280,
  "height": 720,
  "distance": 2000
}
```

- `gps_camera_position` = `[lat, lon, alt_m]` where the camera stands.
- `azimuth` = degrees clockwise from north. `elevation` = degrees above the horizon.
- **A GPS position is required.** A file with only a local `position` (east/north/up) is ignored by the hub with a warning (`services/camera-hub/registry.py`).
- Without a pose file, the node reports no pose. The hub then keeps whatever pose was entered when the camera was added.

## 2. Add the node to a hub scene

The hub must run (for example `docker compose up -d --build`, see [Full stack with mock cameras](full-stack-mock-cameras.md)).

**With the console:** open http://localhost:8080, choose a scene, add a live camera with the address `ws://<pi-ip>:8000`.

**With REST:**

```bash
# 1. find the scene id
curl -s http://localhost:8080/api/scenes | python3 -m json.tool | grep -E '"(scene_id|name)"'

# 2. add the node to that scene
curl -s -X POST http://localhost:8080/api/scenes/<scene_id>/cameras \
     -H 'Content-Type: application/json' \
     -d '{"camera_id":"pi_roof","kind":"remote","url":"ws://<pi-ip>:8000",
          "gps_camera_position":[47.9012,1.9034,118.0],"azimuth":215,"elevation":25,"fov_degrees":78}'
```

- The reply contains the camera's `uid` (`cam_...`). Streams and the dashboard use that uid.
- The pose fields are optional. Without them, the camera is placed at the scene's origin (`store.add_camera`) until the node reports its own pose.
- Use the Pi's **LAN address**, never `127.0.0.1` or `localhost`: inside the hub container, those mean the container itself.

## 3. Check it works

```bash
curl -s http://localhost:8080/api/cameras/<uid>/frame.json        # "frame": {... "ts_source": "sensor_corrected" ...}
curl -s -o /tmp/pi.jpg http://localhost:8080/api/cameras/<uid>/snapshot.jpg
curl -s http://localhost:5000/api/hub                              # the dashboard sees the hub and the camera
docker compose logs -f hub | grep -i pi_roof
```

In the dashboard (http://localhost:5000), **Import scene** → the scene → ▶ on the camera row shows its live feed.

## Does it work if the node's position is not in a scene?

- **The camera itself must belong to a scene.** The hub has no camera outside a scene: `POST /api/scenes/<scene_id>/cameras` needs an existing scene. Create one first in the console (**+ New scene**) or with `POST /api/scenes` if needed.
- **Its position does not have to be inside the scene's cube.** `store.add_camera` and `CameraSpec.apply_pose` accept any GPS position, with no bounds check. The hub streams it and the dashboard draws it wherever its GPS puts it. The dashboard only skips cameras that have no GPS at all (`hub_source.camera_to_dict`).
- **Detection is different.** The detector only looks inside the scene box. A camera whose field of view does not cross that box contributes nothing to the voxels (*inferred* from the ray/voxel design, not tested).
- The pose the node reports (GPS in its pose file) overrides the pose entered by hand. It shows as `pose_source: node` and is saved to the hub state.

## Troubleshooting

| Symptom | Likely cause / check |
|---|---|
| Camera stays `reconnecting` in the hub | From the Docker host: `nc -zv <pi-ip> 8000`. Check the Pi firewall (`sudo ufw allow 8000/tcp`), that the node is running, and that the URL is not `127.0.0.1` |
| `no capture backend available` on the Pi | `picamera2` not installed or not visible (venv without `--system-site-packages`), or no camera device. Try `--capture usb` or `--capture file --file x.mp4` |
| Position never updates from the pose file | the file has no `gps_camera_position` (ENU-only `position` is ignored); wait up to 15 s for the hub's poll |
| Frames arrive but timestamps look wrong | the Pi has no RTC. Make sure NTP runs on the Pi; the hub corrects the offset (`ts_source: sensor_corrected`) and falls back to `receive` when the clock is more than 120 s off |
| Not shown in the dashboard | the dashboard is showing another scene: use **Import scene**, or check `curl localhost:5000/api/hub` (`connected`, camera list) |

Related: [Real Raspberry Pi camera](raspberry-pi.md) · [Camera node service](../services/camera-node.md) · [Camera node protocol](../contracts/camera-node-protocol.md) · [Camera pose update flow](../flows/camera-pose-update.md) · [Running index](README.md)
