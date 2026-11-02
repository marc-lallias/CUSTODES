# skysim: simulated sky cameras (pi_camera_node protocol) + web viewer
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VTK_DEFAULT_OPENGL_WINDOW=vtkEGLRenderWindow

# Python + headless OpenGL through EGL (Mesa llvmpipe renders on the CPU,
# no display and no GPU needed) + a font for the sky / ground labels.
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv \
        libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libglx-mesa0 libgles2 libgbm1 libopengl0 \
        libglib2.0-0 fonts-dejavu-core ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY skysim/ /app/skysim/
COPY tools/ /app/tools/
COPY config/ /app/config/
COPY scenes/ /app/scenes/
RUN mkdir -p /app/output

# 6000-6003: one websocket per camera (ports come from the scene urls)
# 8090: web viewer
EXPOSE 6000-6003 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/state', timeout=4)"
CMD ["python", "-m", "skysim", "--config", "/app/config/sim_config.yaml"]
