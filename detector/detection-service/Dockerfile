# Flying-object detection service.
#
#   docker build -t detector .                          NumPy only (the default)
#   docker build -t detector --build-arg TORCH=cpu .    + PyTorch, CPU wheels
#   docker build -t detector --build-arg TORCH=cuda .   + PyTorch with CUDA (run with --gpus all)
#   docker build -t detector-demo --target demo .       + simulated hub and stand-in dashboard
#
# The image listens on nothing: the service only makes outgoing connections,
# to the hub and to the dashboard named in config.yaml.

FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

ARG TORCH=none
RUN case "$TORCH" in \
      none) ;; \
      cpu)  pip install torch --index-url https://download.pytorch.org/whl/cpu ;; \
      cuda) pip install torch ;; \
      *)    echo "TORCH must be none, cpu or cuda" >&2; exit 1 ;; \
    esac

COPY detector/ detector/
COPY config.yaml .

# not root; /app/debug is where snapshots go when debug.enabled is true
RUN useradd --create-home --uid 10001 detector \
 && mkdir -p /app/debug && chown detector /app/debug
USER detector

ENTRYPOINT ["python", "-m", "detector"]
CMD ["--config", "/app/config.yaml"]


# -- the same image plus the simulated hub and the stand-in dashboard ---------
FROM runtime AS demo
COPY tools/ tools/


# -- `docker build .` with no --target gives the plain service ----------------
FROM runtime
