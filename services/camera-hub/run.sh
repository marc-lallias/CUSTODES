#!/bin/bash
cd "$(dirname "$0")"

# Before the 2026-11 reorganization this hub lived in camera_service/service/hub/ and kept
# its local state (scenes.json, tile cache) in camera_service/service/hub/state/. That folder
# was deliberately NOT moved. Refuse to start on an empty ./state while it still exists, instead
# of silently starting from scratch. Move it once (see docs/architecture/reorganization-report.md):
#   mv ../../camera_service/service/hub/state ./state
LEGACY_STATE=../../camera_service/service/hub/state
if [ ! -e state ] && [ -d "$LEGACY_STATE" ]; then
  echo "run.sh: the hub's local state is still at $(cd "$LEGACY_STATE" && pwd)" >&2
  echo "run.sh: move it here first:  mv $LEGACY_STATE ./state" >&2
  exit 1
fi
mkdir -p state

CAMERAS_DIR=../../infra/cameras \
VIDEO_DIR=../../infra/cameras/source_mp4 \
STATE_DIR=./state \
HTTP_PORT=8080 \
WS_PORT=8765 \
MAP_OFFLINE=0 \
OSM_USER_AGENT="custo-camera-hub/1.0 (marc.lallias@icloud.com)" \
python app.py
