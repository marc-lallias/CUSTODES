# Step by step: a simulated camera in a container

Run one camera node in Docker, feeding it an **mp4** instead of a sensor and a
**camera.json** describing where it stands and where it points, then register it
with the hub.

Everything below was run as written. Adjust paths and the address to taste.

---

## 1. Build the node image

Once, from the repository root:

```bash
docker build -t camera-node ./pi
```

The image works on arm64 (a real Pi) and amd64 (your laptop). It carries three
capture backends — the Pi camera module, a USB camera, and an mp4 — and picks
one at run time.

---

## 2. Put the two files somewhere

The container looks for a video at `/data/mock.mp4` and a pose at
`/data/camera.json`, so only the mounts have to be right.

```bash
mkdir -p ~/sim_north
cp cameras/source_mp4/camera_2.mp4 ~/sim_north/video.mp4
```

Then `~/sim_north/camera.json`:

```json
{
  "position": [-600.0, -400.0, 8.0],
  "azimuth_deg": 45.0,
  "elevation_deg": 70.0,
  "fov_degrees": 78.0
}
```

| field | meaning |
|---|---|
| `position` | metres from the **scene origin**: east, north, up |
| `azimuth_deg` | bearing, clockwise from north (0 = north, 90 = east) |
| `elevation_deg` | degrees above the horizon (90 = straight up) |
| `fov_degrees` | horizontal field of view; the vertical one follows from the aspect ratio |

The hub re-reads this file whenever it changes, so you can re-aim the camera
later without restarting anything.

If your tooling already writes the project's own descriptor, use that instead
and the hub reads it the same way — `coords.origin` is where the camera stands
and `center` is what it looks at:

```json
{
  "center": [0.0, 0.0, 2000.0],
  "size": 4000.0,
  "coords": {"mode": "gps", "origin": [47.9012, 1.9034, 118.0]}
}
```

---

## 3. Start the container

```bash
docker run -d --name sim_north --restart unless-stopped \
  -p 8001:8000 \
  -v ~/sim_north/video.mp4:/data/mock.mp4:ro \
  -v ~/sim_north/camera.json:/data/camera.json:ro \
  -e CAMERA_ID=sim_north \
  -e CAPTURE=file \
  -e FPS=10 \
  camera-node
```

`CAPTURE=file` says "use the mp4"; leave it out and the node looks for a real
camera first and falls back to the video anyway, just more slowly.

Check it came up:

```bash
docker logs sim_north
```

```
INFO  capture backend: file
INFO  camera node sim_north listening on ws://0.0.0.0:8000
```

---

## 4. Confirm the node is talking

Optional, but it separates "the node is broken" from "the hub cannot reach it":

```bash
python3 - <<'EOF'
import asyncio, json, websockets
async def main():
    async with websockets.connect("ws://localhost:8001") as ws:
        hello = json.loads(await ws.recv())
        print("camera:", hello["camera_id"], "| backend:", hello["backend"])
        print("pose:", hello["config"])
asyncio.run(main())
EOF
```

```
camera: sim_north | backend: file
pose: {'position': [-600.0, -400.0, 8.0], 'azimuth_deg': 45.0, ...}
```

---

## 5. Make sure a scene exists

A camera has to live in a scene, because the scene is what `position` is
measured from. If you have none: open the console at <http://localhost:8080>,
press **+ New scene**, drag a square on the map, name it, save.

---

## 6. Add the camera to the hub

**In the console:** **+ Add camera** → *Live (Raspberry Pi)* → pick the scene →
id `sim_north` → address `ws://localhost:8001` → **Add camera**.

**Or over REST:**

```bash
SCENE=$(curl -s localhost:8080/api/scenes \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['scenes'][0]['scene_id'])")

curl -X POST "localhost:8080/api/scenes/$SCENE/cameras" \
  -H 'Content-Type: application/json' \
  -d '{"camera_id":"sim_north","kind":"remote","url":"ws://localhost:8001","fps":10}'
```

Leave the placement fields out: the node reports its own pose and the hub adopts
it, badging the camera **node** in the sidebar.

> **Addresses:** `localhost` works when the hub runs on your machine. If the hub
> is in Docker and the node is on the host, use `ws://host.docker.internal:8001`
> (or the host's LAN address on Linux). If both are in the same compose project,
> use the service name: `ws://pi-mock-1:8000`.

---

## 7. Check it arrived

The feed should appear in the console within a second or two, with a live
timestamp readout under it. Or:

```bash
curl -s localhost:8080/api/cameras | python3 -m json.tool | head -40
```

Look for `"state": "live"` and a `clock_offset` — the second means the hub has
measured the node's clock against its own, so the frame timestamps are on one
timeline.

---

## 8. Re-aim it without restarting

Edit `~/sim_north/camera.json`, change `azimuth_deg` to `215`, save. Within
about fifteen seconds the map cone swings round. Nothing restarts, and no hub
setting changes — the node reported it and the hub believed it.

---

## Several at once

Give each its own port, id and pair of files:

```bash
for n in 1 2 3; do
  docker run -d --name sim_$n -p 800$n:8000 \
    -v ~/sim_$n/video.mp4:/data/mock.mp4:ro \
    -v ~/sim_$n/camera.json:/data/camera.json:ro \
    -e CAMERA_ID=sim_$n -e CAPTURE=file -e FPS=10 \
    camera-node
done
```

Or let compose do it — `docker compose up` already starts two, on 8001 and 8002,
using `pi/pose_mock_1.json` and `pi/pose_mock_2.json`.

---

## When it does not work

| symptom | cause |
|---|---|
| `capture backend: file` missing from the logs | the video is not at `/data/mock.mp4` — check the `-v` path is absolute and the file exists |
| camera shows `reconnecting` in the console | the hub cannot reach the address; try `curl -v telnet://<host>:8001`, and see the note on addresses above |
| camera is live but points nowhere sensible | `camera.json` did not parse; `docker logs sim_north` shows the read error, and the node keeps running with no pose |
| cone is drawn but tiny | `elevation_deg` is near 90, so the ground coverage is genuinely small — that is the camera looking almost straight up |
| everything works, then stops after an edit | the mount is `:ro`; edit the file on the host, not inside the container |

Full option list: [`README.md`](README.md) in this folder.
