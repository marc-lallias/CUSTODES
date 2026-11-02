#!/bin/bash
# Serve the repository root (as before the reorganization, when this script lived there);
# the notebooks are in research/notebook/.
cd "$(dirname "$0")/.."
jupyter notebook --no-browser --port=8888 --ip=0.0.0.0
