#!/bin/bash
# Open the latest debug snapshot in the debug viewer (needs debug.enabled: true in config.yaml).
cd "$(dirname "$0")"
pip install -r ./requirements-viewer.txt
python ./viewer/debug_viewer.py --file ./debug/latest.npz
