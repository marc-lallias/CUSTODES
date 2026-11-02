# Python 3.12 to match the versions pinned in requirements.txt, which is what
# the service was tested against. (The camera node image deliberately stays on
# 3.11 — see pi/Dockerfile — because Debian's python3-picamera2 is built for
# the system interpreter there. Nothing here needs it.)
FROM python:3.12-slim-bookworm

# VTK needs an OpenGL stack even off screen; OSMesa provides it headless and
# xvfb is the fallback when a build has no OSMesa. libGL and libglib are
# OpenCV's runtime needs. DejaVu is the font the map renderer labels with.
# curl is only here for the healthcheck below.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 \
        libglx-mesa0 \
        libgl1-mesa-dri \
        libosmesa6 \
        libglib2.0-0 \
        libsm6 \
        libxext6 \
        libxrender1 \
        libxt6 \
        xvfb \
        fonts-dejavu-core \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first, so editing the service does not reinstall VTK every build.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Exists so the image runs with no volume mounted; compose mounts over it.
RUN mkdir -p /data/cameras/source_mp4 /data/state

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYVISTA_OFF_SCREEN=true \
    LIBGL_ALWAYS_SOFTWARE=1 \
    GALLIUM_DRIVER=llvmpipe \
    CAMERAS_DIR=/data/cameras \
    VIDEO_DIR=/data/cameras/source_mp4 \
    STATE_DIR=/data/state \
    HTTP_PORT=8080 \
    WS_PORT=8765 \
    LOG_LEVEL=INFO \
    MAP_TILE_PROVIDER=osm \
    MAP_TILE_MIN_INTERVAL=0.5 \
    OSM_USER_AGENT=""

# 8080 dashboard and REST, 8765 the websocket API other containers connect to.
EXPOSE 8080 8765

# start-period covers the first scan of the descriptor folder and the sources
# coming up; after that a failing health check means the service is genuinely
# wedged rather than merely busy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://localhost:8080/api/health || exit 1

CMD ["python", "app.py"]
