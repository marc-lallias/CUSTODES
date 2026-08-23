#!/bin/bash
cd "$(dirname "$0")"
mkdir -p state

CAMERAS_DIR=../cameras \
VIDEO_DIR=../cameras/source_mp4 \
STATE_DIR=./state \
HTTP_PORT=8080 \
WS_PORT=8765 \
MAP_OFFLINE=0 \
OSM_USER_AGENT="custo-camera-hub/1.0 (marc.lallias@icloud.com)" \
python app.py
