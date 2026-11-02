#!/bin/bash
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"   # repository root
# Full stack in one shot: pi node, hub, REST add, consumer.
cd "$ROOT/services/camera-node"
python3 pi_camera_node.py --camera-id pi_test --port 8000 --capture file \
  --file "$ROOT/infra/cameras/source_mp4/camera_2.mp4" \
  --fps 10 --max-width 640 > /tmp/pi.log 2>&1 &
PI=$!
sleep 3

cd "$ROOT/services/camera-hub"
CAMERAS_DIR="$ROOT/infra/cameras" \
VIDEO_DIR="$ROOT/infra/cameras/source_mp4" \
STATE_DIR=/tmp/state MAP_OFFLINE=1 python3 app.py > /tmp/hub.log 2>&1 &
HUB=$!
sleep 7

echo "### add the pi over REST"
curl -s -X POST localhost:8080/api/cameras -H 'Content-Type: application/json' \
  -d '{"camera_id":"pi_roof","url":"ws://localhost:8000","fps":10,
       "config":{"center":[600.0,-400.0,900.0],"size":1800.0,
       "coords":{"mode":"gps","origin":[47.898,1.895,120.0]}}}' \
  -o /tmp/add.json -w "  HTTP %{http_code}\n"
sleep 6

echo "### remote camera stream state"
curl -s localhost:8080/api/cameras/pi_roof | python3 -c "
import json,sys; d=json.load(sys.stdin)['stream']
print('  kind=%s state=%s frames=%s fps=%s offset=%s rtt=%s err=%s' % (
  d['kind'], d['state'], d['frames'], d['fps'], d['clock_offset'], d['clock_rtt'], d['last_error']))"

echo "### frame timestamps"
curl -s localhost:8080/api/cameras/pi_roof/frame.json | python3 -c "
import json,sys; f=json.load(sys.stdin)['frame']
print('  ts=%.3f iso=%s src=%s age=%sms device=%s' % (
  f['ts'], f['iso'], f['ts_source'], f['age_ms'], f.get('ts_device')))"

echo "### consumer: subscribe to everything"
cd "$ROOT/services/hub-consumer"
python3 consumer.py --url ws://localhost:8765 --all --duration 6 --print-every 200 2>&1 | tail -8

echo "### health"
curl -s localhost:8080/api/health | python3 -c "
import json,sys; d=json.load(sys.stdin); print('  cameras=%s live=%s' % (d['cameras'], d['live']))"

echo "### remove the pi"
curl -s -X DELETE localhost:8080/api/cameras/pi_roof -o /dev/null -w "  HTTP %{http_code}\n"
curl -s localhost:8080/api/health | python3 -c "
import json,sys; d=json.load(sys.stdin); print('  cameras now=%s' % d['cameras'])"

kill $HUB $PI 2>/dev/null
sleep 1
echo "### hub log errors"
grep -iE "error|traceback|exception" /tmp/hub.log | head -5 || echo "  none"
