source .venv/bin/activate
#python3 yolo_ws_viewer.py --node ws://100.96.246.53:8000 --model yolo11n.pt
# on the laptop — capture pristine, dated frames (skip YOLO for max throughput)
#python3 yolo_ws_viewer.py --node ws://100.96.246.53:8000 --no-yolo
python3 yolo_ws_viewer.py --node ws://172.20.10.10:8000 --no-yolo