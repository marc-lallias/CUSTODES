# The example downstream container: connects to the hub's websocket API, asks
# for cameras, and receives their scene descriptor plus a frame stream with the
# real capture timestamp on every frame.
#
# Python 3.12 to match the pinned websockets version this was tested with.
FROM python:3.12-slim-bookworm

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY consumer.py .

ENV PYTHONUNBUFFERED=1 \
    HUB_URL=ws://hub:8765

# Subscribes to every camera, present and future. Override the command to pick
# specific ones or to write frames out, e.g.
#   command: ["python", "consumer.py", "--cameras", "cam_ab12", "--save-dir", "/captured"]
CMD ["python", "consumer.py", "--all"]
