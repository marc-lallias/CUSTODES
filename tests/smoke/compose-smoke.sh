#!/usr/bin/env bash
# Smoke test of the whole Compose stack, run as a THROW-AWAY isolated copy
# (compose.yaml + infra/compose.isolated.yaml): no published host ports, no fixed
# container names, images tagged custodes-isolated/*, tmpfs instead of the hub-state
# volume and the bind-mounted output folders. Safe to run next to a live deployment.
#
#   tests/smoke/compose-smoke.sh            build, start, check, stop
#   tests/smoke/compose-smoke.sh --no-build use the custodes-isolated/* images as they are
#   tests/smoke/compose-smoke.sh --keep     leave the isolated project running afterwards
#
# Every check runs INSIDE the project network (docker compose exec), so it exercises the
# same service names the application uses (ws://hub:8765, http://dashboard:5000, ...).
set -uo pipefail
cd "$(dirname "$0")/../.."

BUILD=1; KEEP=0
for a in "$@"; do
  case "$a" in --no-build) BUILD=0 ;; --keep) KEEP=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac
done

PROJECT=custodes-smoke
DC=(docker compose -f compose.yaml -f infra/compose.isolated.yaml -p "$PROJECT")
ALL=(--profile sim --profile demo --profile detector-demo)
pass=0; fail=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; fail=$((fail+1)); }
check() { local name=$1; shift; local out; if out=$("$@" 2>&1); then out=$(printf "%s" "$out" | tail -1); ok "$name${out:+  — $out}"; else bad "$name — $(printf "%s" "${out:-no output}" | tail -3 | tr "\n" " ")"; fi; }
py() { local svc=$1; shift; "${DC[@]}" exec -T "$svc" python -c "$*"; }

cleanup() { [ "$KEEP" = 1 ] || "${DC[@]}" "${ALL[@]}" down --remove-orphans >/dev/null 2>&1; }
trap cleanup EXIT

echo "== config"
check "compose config (all profiles, isolated overlay)" "${DC[@]}" "${ALL[@]}" config -q

if [ "$BUILD" = 1 ]; then
  echo "== build"
  check "build all images" "${DC[@]}" "${ALL[@]}" build --quiet
fi

echo "== start: full stack + sim + demo profiles"
check "up -d (hub, pi-mock-1/2, dashboard, detector, skysim, consumer)" \
  "${DC[@]}" --profile sim --profile demo up -d --quiet-pull

echo "== wait for the hub health check"
for i in $(seq 1 60); do
  st=$("${DC[@]}" ps --format '{{.Health}}' hub 2>/dev/null)
  [ "$st" = healthy ] && break; sleep 3
done
[ "$st" = healthy ] && ok "hub container healthy (image HEALTHCHECK /api/health)" || bad "hub not healthy after 180 s (state: $st)"

echo "== mounts"
check "hub sees infra/cameras (descriptor + 4 mp4)" "${DC[@]}" exec -T hub sh -c 'test -f /data/cameras/cameras.json && ls /data/cameras/source_mp4/*.mp4 | wc -l | grep -qx 4 && echo ok'
check "hub state is writable (tmpfs here, hub-state volume normally)" "${DC[@]}" exec -T hub sh -c 'test -f /data/state/scenes.json && echo scenes.json present'
check "pi-mock-1 sees its mp4 and pose file as FILES" "${DC[@]}" exec -T pi-mock-1 sh -c 'test -f /data/mock.mp4 && test -f /data/camera.json && echo ok'
check "detector sees config.yaml as a file" "${DC[@]}" exec -T detector sh -c 'test -f /app/config.yaml && echo ok'
check "skysim sees config + scene" "${DC[@]}" exec -T skysim sh -c 'test -f /app/config/sim_config.yaml && test -f /app/scenes/scene-1.json && echo ok'

echo "== hub REST and the sample scene"
check "hub GET /api/health" "${DC[@]}" exec -T hub curl -fsS -o /dev/null -w '%{http_code}' http://localhost:8080/api/health
SCENE=$(py hub "import json,urllib.request; s=json.load(urllib.request.urlopen('http://localhost:8080/api/scenes')); s=s.get('scenes',s) if isinstance(s,dict) else s; print(s[0]['scene_id'])" 2>/dev/null)
[ -n "$SCENE" ] && ok "hub imported the sample scene from infra/cameras ($SCENE)" || bad "no scene in the hub"

echo "== hub -> camera nodes (camera node protocol, by service name)"
WS_HELLO='import asyncio,json,sys,websockets
async def m(u):
    async with websockets.connect(u, open_timeout=10) as ws:
        d=json.loads(await asyncio.wait_for(ws.recv(),10)); print(d.get("op"), d.get("role"))
asyncio.run(m(sys.argv[1]))'
check "hub container -> ws://pi-mock-1:8000 hello" "${DC[@]}" exec -T hub python -c "$WS_HELLO" ws://pi-mock-1:8000
check "hub container -> ws://pi-mock-2:8000 hello" "${DC[@]}" exec -T hub python -c "$WS_HELLO" ws://pi-mock-2:8000
for i in $(seq 1 40); do "${DC[@]}" ps --format '{{.Health}}' skysim 2>/dev/null | grep -q healthy && break; sleep 3; done
check "hub container -> ws://skysim:6000 hello" "${DC[@]}" exec -T hub python -c "$WS_HELLO" ws://skysim:6000

echo "== live cameras through the hub (remote sources added over REST)"
ADD='import json,sys,urllib.request
scene,cid,url=sys.argv[1:4]
body=json.dumps({"camera_id":cid,"kind":"remote","url":url,"gps_camera_position":[47.9,1.9,100.0],"azimuth":0,"elevation":30,"fov_degrees":60}).encode()
r=urllib.request.urlopen(urllib.request.Request(f"http://localhost:8080/api/scenes/{scene}/cameras",data=body,headers={"Content-Type":"application/json"},method="POST"))
print(json.load(r).get("uid") or "added")'
FRAME='import json,sys,time,urllib.request
uid=sys.argv[1]
for _ in range(40):
    try:
        h=json.load(urllib.request.urlopen(f"http://localhost:8080/api/cameras/{uid}/frame.json")).get("frame") or {}
        if h.get("ts"): print(h.get("ts_source"), "seq", h.get("seq")); sys.exit(0)
    except Exception: pass
    time.sleep(1)
sys.exit("no frame")'
if [ -n "$SCENE" ]; then
  for pair in "smoke_pi:ws://pi-mock-1:8000" "smoke_sky:ws://skysim:6000"; do
    cid=${pair%%:*}; url=${pair#*:}
    uid=$("${DC[@]}" exec -T hub python -c "$ADD" "$SCENE" "$cid" "$url" 2>&1 | tail -1)
    case "$uid" in cam_*) ok "hub REST add camera $cid -> $url ($uid)";;
                   *) bad "hub REST add camera $cid: $uid"; continue;; esac
    check "frames from $url arrive in the hub (frame.json)" "${DC[@]}" exec -T hub python -c "$FRAME" "$uid"
  done
fi

echo "== dashboard -> hub"
HUBSTATE='import json,time,urllib.request
for _ in range(30):
    d=json.load(urllib.request.urlopen("http://localhost:5000/api/hub"))
    if d.get("connected") and d.get("updates"): print("connected, updates", d["updates"]); raise SystemExit(0)
    time.sleep(1)
raise SystemExit("not connected: %s" % d.get("last_error"))'
check "dashboard GET / (page served)" "${DC[@]}" exec -T dashboard python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:5000/').status)"
check "dashboard -> hub websocket (GET /api/hub connected)" "${DC[@]}" exec -T dashboard python -c "$HUBSTATE"
SNAP='import json,time,urllib.request
uid=None
for _ in range(30):
    d=json.load(urllib.request.urlopen("http://localhost:5000/api/hub"))
    cams=((d.get("scene") or {}).get("cameras")) or []
    if cams: uid=cams[0]["id"]; break
    time.sleep(1)
if not uid: raise SystemExit("the dashboard knows no hub camera")
r=urllib.request.urlopen(f"http://localhost:5000/api/cameras/{uid}/snapshot.jpg")
print(r.status, r.headers.get("Content-Type"), len(r.read()), "bytes of", uid, "via the hub")'
check "dashboard -> hub HTTP proxy (snapshot.jpg)" "${DC[@]}" exec -T dashboard python -c "$SNAP"

echo "== detector -> hub, detector -> dashboard"
for i in $(seq 1 30); do "${DC[@]}" logs detector 2>&1 | grep -q "connected to hub" && break; sleep 2; done
check "detector connected to ws://hub:8765" sh -c "${DC[*]} logs detector 2>&1 | grep -m1 -o 'connected to hub.*'"
for i in $(seq 1 30); do "${DC[@]}" logs detector 2>&1 | grep -q "output dashboard ready" && break; sleep 2; done
check "detector Socket.IO output to http://dashboard:5000 ready" sh -c "${DC[*]} logs detector 2>&1 | grep -m1 -o 'output dashboard ready'"

echo "== example consumer (profile demo)"
for i in $(seq 1 30); do "${DC[@]}" logs consumer 2>&1 | grep -q " seq " && break; sleep 2; done
check "consumer receives frames from ws://hub:8765" sh -c "${DC[*]} logs consumer 2>&1 | grep -m1 ' seq ' | cut -c1-90"

echo "== skysim viewer"
check "skysim GET /api/state" "${DC[@]}" exec -T skysim python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8090/api/state').status)"

echo "== skysim: a recorded scenario, picked while the hub is connected"
PICK='import json,urllib.request
r=urllib.request.Request("http://127.0.0.1:8090/api/scenario",data=json.dumps({"name":"empty-sky"}).encode(),method="POST")
print(urllib.request.urlopen(r).read().decode())'
check "skysim POST /api/scenario empty-sky" "${DC[@]}" exec -T skysim python -c "$PICK"
VIDEO='import json,sys,time,urllib.request
for _ in range(150):
    h=json.load(urllib.request.urlopen(f"http://localhost:8080/api/cameras/{sys.argv[1]}/frame.json")).get("frame") or {}
    if "loop" in (h.get("extra") or {}): print("seq", h.get("seq"), "loop", h["extra"]["loop"]); sys.exit(0)
    time.sleep(1)
sys.exit("the hub got no frame of a video in 150 s")'
check "its video is generated, then played to the hub (camera smoke_sky)" "${DC[@]}" exec -T hub python -c "$VIDEO" "$uid"

echo "== detector-demo profile: detector against the stand-ins"
check "up -d detector-demo (mock-hub, mock-dashboard)" "${DC[@]}" --profile detector-demo up -d --quiet-pull detector-demo
for i in $(seq 1 30); do "${DC[@]}" logs detector-demo 2>&1 | grep -q "connected to hub" && break; sleep 2; done
check "detector-demo connected to ws://mock-hub:8765" sh -c "${DC[*]} logs detector-demo 2>&1 | grep -m1 -o 'connected to hub.*'"
for i in $(seq 1 30); do "${DC[@]}" logs detector-demo 2>&1 | grep -q "output dashboard ready" && break; sleep 2; done
check "detector-demo output to http://mock-dashboard:5000 ready" sh -c "${DC[*]} logs detector-demo 2>&1 | grep -m1 -o 'output dashboard ready'"

echo
echo "smoke: $pass passed, $fail failed"
[ "$fail" = 0 ]
