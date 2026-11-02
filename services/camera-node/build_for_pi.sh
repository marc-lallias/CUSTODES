#!/bin/bash
# Build the camera node image for a 64-bit Raspberry Pi and load it on the Pi over ssh.
docker buildx build --platform linux/arm64 -t camera-node:arm64 --load "$(dirname "$0")"
docker save camera-node:arm64 | gzip | ssh marc@100.96.246.53 'gunzip | docker load'
