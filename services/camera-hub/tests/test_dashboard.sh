#!/bin/bash
HUB_DIR="$(cd "$(dirname "$0")/.." && pwd)"   # services/camera-hub
ROOT="$(cd "$HUB_DIR/../.." && pwd)"          # repository root
cd "$HUB_DIR"
rm -rf /tmp/state && mkdir -p /tmp/state
CAMERAS_DIR="$ROOT/infra/cameras" \
VIDEO_DIR="$ROOT/infra/cameras/source_mp4" \
STATE_DIR=/tmp/state MAP_OFFLINE=1 python3 app.py > /tmp/hub.log 2>&1 &
HUB=$!
sleep 7

echo "### dashboard page"
curl -s localhost:8080/ -o /tmp/dash.html -w "  HTTP %{http_code}  %{size_download} bytes\n"
grep -c "feedGrid\|timebase\|staticMap" /tmp/dash.html | xargs echo "  key elements found:"
grep -o 'HUB_SETTINGS = {[^<]*' /tmp/dash.html | head -c 200; echo

echo "### static assets"
for f in style.css app.js; do
  curl -s -o /dev/null -w "  $f HTTP %{http_code} %{size_download} bytes\n" localhost:8080/static/$f
done

echo "### endpoints used by the dashboard"
for ep in /api/health /api/cameras /api/consumers /api/map/geojson /api/stats; do
  curl -s -o /tmp/ep.json -w "  $ep HTTP %{http_code} %{size_download}b\n" localhost:8080$ep
done

echo "### geojson shape"
curl -s localhost:8080/api/map/geojson | python3 -c "
import json,sys
d=json.load(sys.stdin)
roles={}
for f in d['features']: roles[f['properties']['role']]=roles.get(f['properties']['role'],0)+1
print('  features:', len(d['features']), roles)"

echo "### map render endpoint"
for v in 3d top flat; do
  curl -s -o /tmp/m_$v.png -D /tmp/h_$v.txt -w "  view=$v HTTP %{http_code} %{size_download}b" "localhost:8080/api/map/render.png?view=$v&w=800&h=520&fresh=1"
  grep -i "x-render-backend" /tmp/h_$v.txt | tr -d '\r' | sed 's/^/ /'
done

echo "### mjpeg stream (3 seconds)"
timeout 3 curl -s localhost:8080/api/cameras/camera_1/stream.mjpg -o /tmp/stream.bin
python3 -c "
d=open('/tmp/stream.bin','rb').read()
print('  bytes:', len(d), ' boundaries:', d.count(b'--frameboundary'), ' has timestamps:', d.count(b'X-Frame-Timestamp'))"

echo "### restart endpoint"
curl -s -X POST localhost:8080/api/cameras/camera_1/restart -o /dev/null -w "  HTTP %{http_code}\n"

kill $HUB 2>/dev/null
sleep 1
echo "### errors in log"
grep -iE "error|traceback|exception" /tmp/hub.log | head -5
