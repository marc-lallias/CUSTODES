---
type: service
status: current
confidence: verified
service_id: camera-node
---
# Service: Camera node (Raspberry Pi)

## Responsibility

Runs on (or stands in for) one camera. Captures frames, stamps each with the capture time, and serves them over one WebSocket to the [camera hub](camera-hub.md). Reports its own pose from a JSON config file that is re-read when it changes on disk.

## Implementation locations

- Source: `camera_service/service/pi/pi_camera_node.py` (single file; protocol in its module docstring).
- Capture backends (`CAPTURE` / `--capture`): `picamera2`, `usb`, `file` (loops an mp4), `auto`.
- CLI flags: `--camera-id --host --port --capture --device --file --width --height --max-width --fps --quality --format --config-file --azimuth --elevation --fov --gps --distance --always-capture`.
- Dockerfile: `camera_service/service/pi/Dockerfile` (python:3.11-slim-bookworm; `python3-picamera2` from apt when available).
- Build helpers: `camera_service/service/build_pi.sh`, `build_for_pi.sh`.
- Dependencies: `pi/requirements.txt` (opencv-python-headless, numpy, websockets).

## Runtime

- Port: `PORT` (default 8000), `HOST` 0.0.0.0.
- Env defaults (Dockerfile): `CAMERA_ID`, `HOST`, `PORT`, `CAPTURE`, `FPS`, `QUALITY`, `WIDTH`, `HEIGHT`, `MAX_WIDTH`, `FILE=/data/mock.mp4`, `CONFIG_FILE=/data/camera.json`.
- Compose (`camera_service/service/docker-compose.yml`): two mocks, `pi-mock-1` (`8001:8000`, `CAMERA_ID=pi_mock_1`) and `pi-mock-2` (`8002:8000`, `CAMERA_ID=pi_mock_2`), both `CAPTURE=file`.
- Volumes (read-only, not stateful): `./cameras/source_mp4/camera_2.mp4` or `camera_3.mp4` → `/data/mock.mp4`; `./pi/pose_mock_1.json` or `pose_mock_2.json` → `/data/camera.json`.
- Health check: none declared.

## Interfaces

| Direction | Other service | Contract | Evidence |
|---|---|---|---|
| In (server) | [Camera hub](camera-hub.md) `RemoteFrameSource` | [Camera node protocol](../contracts/camera-node-protocol.md) | `pi_camera_node.py` dispatch around lines 432–461 |
| Out (frames) | Hub | [Camera frame envelope](../contracts/camera-frame-envelope.md) | `pi_camera_node.py` |
| In (server) | YOLO viewer dev tool | same protocol | `camera_service/service/yolo-viewer/yolo_ws_viewer.py` |

## Important workflows

- [Live frame streaming](../flows/live-frame-streaming.md)
- [Camera pose update from a node](../flows/camera-pose-update.md)

## Testing and change impact

- `camera_service/test/test_reconnect.py` starts this node as a subprocess (hard-coded paths).
- A protocol change must be mirrored in [skysim](skysim.md) `skysim/node_server.py`, which claims message-for-message compatibility.

## Unknowns / evidence

- Real Pi deployment (host, network, NTP) is not described in config — Unknown.
- `yolo-viewer/run-yolo.sh` contains hard-coded private LAN addresses for a node; treat as developer-local.
