#!/bin/bash
# Build the camera node image for this machine's architecture.
docker build -t camera-node "$(dirname "$0")"
