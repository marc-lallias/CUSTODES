# Camera node image. Builds for arm64 (Raspberry Pi 4/5, 64 bit OS) and amd64
# (handy for testing the node on a laptop with the file or usb backend).
#
#   docker build -t camera-node services/camera-node   (from the repository root)
#   docker run --rm -p 8000:8000 --device /dev/video0 camera-node
#
# For the CSI ribbon camera on a Pi you also need the libcamera stack from the
# host, so run it with:
#   docker run --rm -p 8000:8000 \
#     --device /dev/video0 --device /dev/media0 \
#     -v /run/udev:/run/udev:ro camera-node

FROM python:3.11-slim-bookworm

# python3-picamera2 is the Pi camera module stack. It exists on arm64; on amd64
# apt has no such package, so the install is retried without it and the node
# falls back to a USB camera or an mp4. The comment is kept outside the RUN
# because a comment inside a line continuation is ambiguous across builders.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 \
        libglib2.0-0 \
        python3-picamera2 \
    || apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    ; rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pi_camera_node.py .

# picamera2 comes from apt into the system python; let the venv-free image see it
# FILE and CONFIG_FILE default to /data, so mounting a video and a camera.json
# at those two paths is all the simulator needs — no extra -e flags. Both are
# optional: with no video the node falls back to a real camera, and with no
# camera.json it simply reports no pose.
ENV PYTHONPATH=/usr/lib/python3/dist-packages \
    PYTHONUNBUFFERED=1 \
    CAMERA_ID=pi_camera \
    HOST=0.0.0.0 \
    PORT=8000 \
    CAPTURE=auto \
    FPS=15 \
    QUALITY=80 \
    WIDTH=1280 \
    HEIGHT=720 \
    MAX_WIDTH=1280 \
    FILE=/data/mock.mp4 \
    CONFIG_FILE=/data/camera.json

EXPOSE 8000

CMD ["python", "pi_camera_node.py"]
