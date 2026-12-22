---
type: architecture
status: current
confidence: verified
---
# Startup dependencies

What must be up before what, what each service does while a peer is missing, and how it recovers. Covers the
single Compose project in `compose.yaml` (project name `custodes`) and the application code that actually handles
readiness. Facts were checked against the code on 2026-11-01. Lines marked *inferred* follow from reading the
code but were not exercised.

**The short version:**

- **`depends_on` only orders container start.** Every `depends_on` in `compose.yaml` resolves to
  `condition: service_started` (confirmed with `docker compose --profile '*' config`). Compose starts the hub
  *container* before the dashboard, detector and consumer containers. It does **not** wait for the hub process to
  listen on 8765/8080, and it does **not** wait for the hub's health check.
- **Readiness is handled by the applications.** The dashboard, the detector and the hub's camera sources all
  reconnect by themselves. **One exception: the example consumer does not reconnect at all.** It relies on Docker's
  `restart: unless-stopped`.
- **Nothing depends on the dashboard, the camera nodes or skysim at the Compose level.** These links exist only at
  runtime, through URLs held in configuration or in the hub's state.

## Compose start order

Arrows point from the service that waits to the one it waits for. All edges are `service_started`.

```mermaid
flowchart BT
  subgraph profDefault["default (no profile)"]
    H[hub]
    P1[pi-mock-1]
    P2[pi-mock-2]
    D[dashboard]
    X[detector]
  end
  subgraph profDemo["profile demo"]
    C[consumer]
  end
  subgraph profSim["profile sim"]
    S[skysim]
  end
  subgraph profDetDemo["profile detector-demo"]
    MH[mock-hub]
    MD[mock-dashboard]
    DD[detector-demo]
  end
  D -- "service_started" --> H
  X -- "service_started" --> H
  C -- "service_started" --> H
  DD -- "service_started" --> MH
  DD -- "service_started" --> MD
```

| Service | `depends_on` (resolved) | Health check (from the image) | Restart policy | Evidence |
|---|---|---|---|---|
| hub | — | `curl -fsS http://localhost:8080/api/health`, interval 30 s, timeout 5 s, start-period 30 s, retries 3 | `unless-stopped` | `compose.yaml:24-61`, `services/camera-hub/Dockerfile:58-59` |
| pi-mock-1, pi-mock-2 | — | none | `unless-stopped` | `compose.yaml:68-101` |
| dashboard | hub: `service_started`, required | none | `unless-stopped` | `compose.yaml:107-136` |
| detector | hub: `service_started`, required | none | `unless-stopped` | `compose.yaml:143-163` |
| consumer (profile `demo`) | hub (short form = `service_started`) | none | `unless-stopped` | `compose.yaml:171-183` |
| skysim (profile `sim`) | — | `GET http://127.0.0.1:8090/api/state`, interval 30 s, timeout 5 s, start-period 90 s | `unless-stopped` | `compose.yaml:189-214`, `services/skysim/Dockerfile:33-34` |
| mock-hub, mock-dashboard (profile `detector-demo`) | — | none | **none** | `compose.yaml:221-235` |
| detector-demo (profile `detector-demo`) | mock-hub, mock-dashboard (short form = `service_started`) | none | **none** | `compose.yaml:237-250` |

What this means in practice:

- `required: true` (the default, shown by `docker compose config`) means that `docker compose up -d dashboard` also
  starts the hub. To start only the named service, use `--no-deps`, for example `docker compose up -d --no-deps detector`
  when the hub runs elsewhere. See [Startup scenarios](../operations/startup-scenarios.md).
- No `depends_on` uses `condition: service_healthy`, and none sets `restart: true`. So restarting or recreating the hub
  does **not** make Compose restart the dashboard or the detector. They notice the dropped socket and reconnect.
- The health checks are informational: `docker compose ps` shows them, and `docker compose up --wait` exists
  (help text: "Wait for services to be running|healthy. Implies detached mode."). `--wait` was not exercised against
  this project.
- The hub health check covers **HTTP only**. `/api/health` answers `"status": "ok"` whenever the HTTP server
  responds. It reports camera and live counts, but it never fails because no camera is live
  (`services/camera-hub/web.py:132-148`). The hub starts its websocket server (`app.py:141`) before the HTTP thread
  (`app.py:163`), so a healthy hub has already opened 8765 (*inferred* from the order; both run in one process).

## Runtime dependencies

Arrows point from the side that **opens** the connection. Solid = needed for that service's main job.
Dashed = optional or degraded-mode. Numbers refer to the sections below.

```mermaid
flowchart LR
  B[Browser]
  CDN[("CDNs: unpkg, cdn.socket.io,<br/>Google Fonts, Carto, AWS DEM")]
  OSM[("Tile server<br/>MAP_TILE_PROVIDER")]
  F[("infra/cameras/source_mp4<br/>bind mount, read only")]
  H["hub<br/>HTTP :8080 · WS :8765"]
  P["pi-mock-1 / pi-mock-2 / real Pi<br/>WS :8000"]
  S["skysim (profile sim)<br/>WS :6000-6003"]
  D["dashboard<br/>:5000"]
  X["detector<br/>no listener"]
  C["consumer (profile demo)"]
  H -- "5: WS, backoff 1→30 s" --> P
  H -. "6: WS, backoff 1→30 s" .-> S
  H -- "7: file read, no retry" --> F
  H -. "9: HTTPS, disk cache, stale fallback" .-> OSM
  D -- "1: WS, fixed 5 s retry" --> H
  D -. "2: HTTP MJPEG proxy, no retry (502)" .-> H
  X -- "3: WS, backoff 1→30 s" --> H
  X -. "4: Socket.IO, backoff 1→30 s" .-> D
  C -- "8: WS, NO reconnect" --> H
  B -- "Socket.IO + HTTP" --> D
  B -- "12: HTTP + WS, retry 1→15 s" --> H
  B -. "10: scripts, styles, fonts" .-> CDN
```

```mermaid
flowchart LR
  DD["detector-demo"] -- "11: WS ws://mock-hub:8765, backoff 1→30 s" --> MH["mock-hub<br/>:8765, no host port"]
  DD -- "11: Socket.IO http://mock-dashboard:5000, backoff 1→30 s" --> MD["mock-dashboard<br/>host :5001"]
```

## Dependency summary

| # | Dependency | Why | Required? | Must be healthy first? | Retry handled by | If it goes away | Recovery |
|---|---|---|---|---|---|---|---|
| 1 | dashboard → hub WS | Import scenes and camera poses, follow `registry_event` | Optional (`HUB_ENABLED=0` disables) | No | `HubClient._run`, fixed `HUB_RECONNECT_S` = 5 s | Last scene stays on the map. `/api/hub` shows `connected: false` | Automatic. Re-lists on reconnect |
| 2 | dashboard → hub HTTP | MJPEG and snapshot proxy for video cards | Optional (only open cards) | No | None. One `urlopen` per request | HTTP 502 for that card | Close and reopen the card |
| 3 | detector → hub WS | Frames and scene/camera list (its input) | Required for detection; the process keeps running | No | `HubClient.run`, 1 s doubling to 30 s | Frame buffers cleared, no detections | Automatic. Re-lists and re-subscribes |
| 4 | detector → dashboard | Push `voxel_update` / `detector_info` | Optional (an output) | No (not even in `depends_on`) | `OutputSink._run`, 1 s doubling to 30 s | Results queue (4 max, oldest dropped). Detection continues | Automatic |
| 5 | hub → camera nodes | Live frames and pose from a node | Optional per camera | No (no `depends_on`) | `RemoteFrameSource._run`, 1 s doubling to 30 s | Camera stays registered, state `reconnecting` | Automatic. Subscriptions stay bound |
| 6 | hub → skysim | Simulated cameras (same protocol as 5) | Optional (profile `sim`) | No | Same as 5 | Same as 5 | Same as 5, if the camera URL is reachable |
| 7 | hub → mp4 files | File cameras (`kind: file`) | Optional per camera | — | **None** | Source state `error`, stays there | Manual: restart the camera or sync-restart |
| 8 | consumer → hub | Example downstream client | Required | No | **None in code**. Docker `restart: unless-stopped` | Process exits | Container restarted by Docker |
| 9 | hub → OSM tiles | Map backgrounds, console tile proxy | Optional (`MAP_OFFLINE=1`) | — | No loop. 403/429 back-off window | Cached or stale tiles. Browser redirected upstream | Automatic on the next request |
| 10 | browser → CDNs | MapLibre, deck.gl, Socket.IO client, fonts, base map | Required for the dashboard UI (fonts optional) | — | Browser only | Dashboard page has no map or live updates (*inferred*) | Reload the page |
| 11 | detector-demo → mock-hub / mock-dashboard | Try the detector without cameras | Required for the demo | No | Same code as 3 and 4 | Same as 3 and 4. Mocks have no restart policy | Start the mock again |
| 12 | hub console (browser) → hub WS | Telemetry, live list | Required for the console's live view | — | `connectWs`, 1 s doubling to 15 s | Badge shows "reconnecting" | Automatic |

## Details per dependency

### 1. Dashboard → hub websocket

- **Why:** the hub is the source of truth for scenes and poses. The dashboard sends `list` and re-sends it on
  every `registry_event`. It never subscribes to frames (`services/dashboard/hub_client.py`, module docstring and
  `_session`, lines 139-169). Contract: [Hub WebSocket API](../contracts/hub-websocket-api.md). Flow:
  [Hub scenes to dashboard](../flows/hub-scenes-to-dashboard.md).
- **Address:** `HUB_WS_URL`, Compose default `ws://hub:8765` (`compose.yaml` `dashboard.environment`). The code
  default is `ws://localhost:8765` (`services/dashboard/config.py:71`).
- **Required / optional:** optional. With `HUB_ENABLED=0` the client is never started (`config.py:70`,
  `app.py:332-333`). If the `websockets` package is missing, the client disables itself with a log line and does
  not retry (`hub_client.py:78-85`).
- **Must the hub be healthy?** No. `depends_on: hub: condition: service_started` (`compose.yaml:132-134`).
- **Retry:** `HubClient._run` (`hub_client.py:116-137`) loops until `stop()`. Any exception is recorded and
  the client then waits a **fixed** `reconnect_s` with no back-off. The delay comes from `HUB_RECONNECT_S`,
  default 5 s (`config.py:75`, passed in `app.py:306-310`), with a floor of 0.5 s (`hub_client.py:56`).
  `_note_error` logs a failure only when its text changes (`hub_client.py:195-200`), so a hub that stays down
  does not flood the log.
- **When the hub goes away:** `connected` becomes false (`hub_client.py:129`). `GET /api/hub` reports
  `connected` and `last_error` (`hub_client.py:99-107`, `app.py:313-325`). The browser's hub panel shows
  "No hub at … Retrying…" (`static/js/dashboard.js:481-486`). `HubClient` has no disconnect callback, so the last
  scene received stays on the map (*inferred*).
- **Recovery:** automatic, at most `HUB_RECONNECT_S` after the hub listens again. A new session waits for
  `welcome`, then sends `list` at once (`hub_client.py:150-152`, `_refresher` 171-185). If the thread itself
  dies (an exception escaping `_run`), it logs `[hub] client thread stopped` and is **not** restarted
  (`hub_client.py:110-114`). Only a dashboard restart brings it back.

### 2. Dashboard → hub HTTP (MJPEG / snapshot proxy)

- **Why:** video cards show the hub's MJPEG stream through the dashboard. The page stays same-origin and only the
  dashboard has to reach the hub (`services/dashboard/app.py:165-206`, `_proxy_hub`). Only cameras the hub has
  reported can be proxied. Others get 404 (`app.py:174-175`). Contract:
  [Dashboard HTTP API](../contracts/dashboard-http-api.md).
- **Address:** `HUB_HTTP_URL`, Compose default `http://hub:8080`. Code default `http://localhost:8080` (`config.py:73`).
- **Required / optional:** optional. It is used only while a live card is open.
- **Retry:** none on the server. Each request makes one `urllib.request.urlopen` with timeout
  `HUB_STREAM_TIMEOUT_S` (default 20 s, `config.py:79`). A failure returns HTTP 502
  `hub unreachable at …` (`app.py:179-181`). According to `config.py:76-78`, the same timeout drops a stream
  that sends no byte for that long.
- **Browser side:** the `<img>` error handler only shows a message (`dashboard.js:857-861`). There is no
  retry timer. A card is re-pointed only when its URL changes after a scene update (`reconcileVideoCards`,
  `dashboard.js:930-950`).
- **Recovery:** close and reopen the card. Reopening adds a cache-busting `t=` parameter (`dashboard.js:856`).
- **Related limit:** every open MJPEG feed holds one hub waitress thread (`HTTP_THREADS: 64`, comment in
  `compose.yaml`).

### 3. Detector → hub websocket

- **Why:** the detector's only input. It reads the `welcome`, sends `list` once and `subscribe` once (cameras from
  `hub.cameras`, default `"*"`, payload `jpeg`). It re-sends `list` on every `registry_event`
  (`services/detector/detector/hub_client.py:77-104`, `125-129`). It pings for the clock offset: every 1 s for the
  first 3 pings, then every `ping_every_s` = 10 s (`hub_client.py:139-147`). A `"*"` subscription makes the hub
  attach cameras added later by itself (`services/camera-hub/hub_ws.py:322-323`, `382-386`). Flow:
  [Live frame streaming](../flows/live-frame-streaming.md).
- **Address:** `HUB_URL`, Compose default `ws://hub:8765`. `config.yaml` uses `${HUB_URL:-ws://localhost:8765}`
  (`services/detector/config.yaml:95`).
- **Required / optional:** required for any detection. The process keeps running without the hub.
- **Must the hub be healthy?** No. `service_started` (`compose.yaml:161-163`).
- **Retry:** `HubClient.run` (`hub_client.py:52-75`) uses exponential back-off. It starts at
  `hub.reconnect_min_s` = 1 and doubles up to `hub.reconnect_max_s` = 30 (`config.yaml:100-101`; code defaults
  `detector/config.py:74-75`). The delay resets to the minimum after a session that had connected
  (`hub_client.py:68-70`). Connect and welcome each time out after 10 s (`hub_client.py:78-80`). Network errors
  are logged. A URL pointing at `localhost` inside a container also gets a one-time hint (`container_hint`,
  `detector/config.py:279-292`). Other exceptions are logged with a traceback and retried too (`hub_client.py:66-67`).
- **When the hub goes away:** `on_disconnect` makes the service clear every pipeline's frame-sync buffer
  (`detector/service.py:285-287`). With no frames, no detections are produced (*inferred*).
- **Recovery:** automatic. The new session lists and subscribes again.

### 4. Detector → dashboard (Socket.IO output)

- **Why:** push `voxel_update` (and `detector_info`, which the dashboard ignores today) to the map
  (`services/detector/config.yaml:106-122`, `detector/outputs/dashboard.py`). Contract:
  [Detector → dashboard Socket.IO](../contracts/detector-dashboard-socketio.md). Flow:
  [Detection voxels to dashboard](../flows/detection-voxels-to-dashboard.md).
- **Address:** `DASHBOARD_URL`, Compose default `http://dashboard:5000`.
- **Required / optional:** optional. It is one output among possibly several. Compose does **not** declare a
  `depends_on` from detector to dashboard: `docker compose up -d detector` starts the hub but not the dashboard.
- **Retry:** the base class `OutputSink._run` (`detector/outputs/base.py:103-134`) owns retries. If `open()` or
  `handle()` raises, the sink is closed and the next attempt waits `pause`. The pause starts at `retry_s` (option,
  default 1.0 s, `base.py:47`), doubles each time and is capped at **30 s hard-coded** (`base.py:134`). It resets
  after a successful `open` (`base.py:109`). The Socket.IO client itself is created with `reconnection=False`, so it
  does not retry on its own (`outputs/dashboard.py:116`). Connect waits at most 5 s (`dashboard.py:120`).
- **When the dashboard goes away:** detection is never blocked. `publish()` drops the result into a deque of
  `queue` = 4 entries and discards the oldest when it is full (`base.py:48`, `73-79`). A lost connection is noticed
  only when the next item is handled (`dashboard.py:140-142`).
- **Recovery:** automatic. On a new `open`, `detector_info` is marked as not sent, so it is sent again
  (`dashboard.py:126`). Results still in the deque are sent after reconnecting (*inferred* from the deque logic).

### 5. Hub → camera nodes (pi-mock-1, pi-mock-2, a real Raspberry Pi)

- **Why:** live frames and the node's own pose. The hub is the websocket **client** (`RemoteFrameSource`,
  `services/camera-hub/sources/remote_source.py`, built in `registry.py:92-100`). Contract:
  [Camera node protocol](../contracts/camera-node-protocol.md). Flow:
  [Camera pose update](../flows/camera-pose-update.md).
- **Address:** each remote camera's `url`, stored in the hub's state (`scenes.json` in volume `hub-state`), **not**
  in `compose.yaml`. The committed descriptor `infra/cameras/cameras.json` defines only file cameras. Remote
  cameras are added from the console or with `POST /api/scenes/<scene_id>/cameras` (`web.py:262-269`). From
  inside this project the mocks are `ws://pi-mock-1:8000` and `ws://pi-mock-2:8000`. Contract:
  [Hub REST API](../contracts/hub-rest-api.md).
- **Required / optional:** optional. The hub starts with no node reachable. Compose has no `depends_on` between
  the hub and the mocks.
- **Retry:** `RemoteFrameSource._run` (`remote_source.py:84-116`). The back-off starts at 1 s (line 85), doubles
  after each failure and is capped at 30 s (line 116). It resets to 1 s on a successful connect (line 98).
  `open_timeout` is `connect_timeout` = 10 s (lines 50, 91). `ping_interval`/`ping_timeout` 20 s detect a dead
  link (lines 93-94). Each session sends `hello`, syncs the clock and asks `get_config`. The clock is re-synced
  every `sync_interval` = 60 s and the pose re-polled every `config_interval` = 15 s (lines 49-51, 137-143). The
  registry imports this module (`registry.py:18`). The root-level `services/camera-hub/remote_source.py` is a
  stale copy (see [Duplicated code](code-copies.md)).
- **When the node goes away:** the camera stays registered. Its state goes `error` then `reconnecting`, and
  `stats.errors` and `last_error` are updated (`remote_source.py:104-110`). The source object is not replaced, so
  hub websocket subscribers stay bound to it (*inferred*).
- **Recovery:** automatic, within at most 30 s of the node coming back. `tests/integration/test_reconnect.py`
  exercises this against the real node script (12/12 passed on 2026-11-01).

### 6. Hub → skysim

- **Why:** simulated sky cameras that speak the node protocol (`services/skysim/skysim/node_server.py`, `hello`
  with `role: camera_node`). skysim makes no outgoing connection.
- **Mechanism, retry, failure, recovery:** identical to section 5 (`RemoteFrameSource`).
- **Address pitfall:** `services/skysim/scenes/scene-1.json` contains `ws://127.0.0.1:6000`–`6003`. Inside the hub
  container, 127.0.0.1 is the hub itself. A scene imported unchanged would stay `reconnecting` for ever, retrying
  every 30 s (*inferred*). From this project the address is `ws://skysim:600x` (comment in `compose.yaml` at
  `skysim`). The fix is changing the camera's `url` (console or `PATCH /api/cameras/<camera_id>`). A changed URL
  triggers a camera restart (`store.py:268-271` → `registry.restart_camera`, `web.py:276-283`).
- **Recorded scenarios:** while the video of a [recorded scenario](../running/simulation-scenarios.md) is being made
  (about 30 s for a minute of four cameras), skysim already accepts the hub's connection and sends no frame yet.
  So the hub has images the moment the video exists, instead of up to 30 s later.
- **Profile:** `sim`. If the hub has cameras that point at skysim and skysim is not started, those cameras
  stay `reconnecting`. skysim's health check (start-period 90 s) is not used by any `depends_on`.

### 7. Hub → mp4 files

- **Why:** file cameras (`kind: file`) play `VIDEO_DIR` = `/data/cameras/source_mp4`. That folder comes from the
  read-only bind mount `./infra/cameras:/data/cameras:ro`. At start the hub loads `scenes.json`, imports new
  descriptors from `CAMERAS_DIR` and starts the sources (`services/camera-hub/app.py:135-139`).
- **Required / optional:** optional per camera.
- **Retry:** **none.** `FileFrameSource._run` sets state `error` with `missing video file …` and returns when the
  file is absent (`sources/file_source.py:60-64`). A file that cv2 cannot open raises and ends in state `error`
  (`file_source.py:100-104`, `124-126`). `FrameSource._supervise` does not restart a finished source
  (`sources/base.py:121-129`). At the end of the file, playback loops (`file_source.py:158-165`).
- **Recovery:** manual. Use `POST /api/cameras/<camera_id>/restart` (`web.py:303`, `registry.restart_camera`
  140-155) or `POST /api/cameras/sync-restart` (`web.py:333-337`, `registry.sync_restart` 185-224). See
  [Synchronised mp4 restart](../flows/mp4-sync-restart.md).
- **Known gap (*inferred*):** `sync_restart` notifies the event `sync_restart` without a `camera_id`
  (`registry.py:223`). The hub websocket rebinds subscriptions only on `camera_restarted` (`hub_ws.py:387-394`),
  so existing subscribers can stay bound to the stopped sources. A single-camera restart does send
  `camera_restarted` (`registry.py:155`) and is rebound.

### 8. Consumer → hub (profile `demo`)

- **Why:** the example downstream client. It lists, subscribes (`--all`) and writes frames under `/captured`
  (`services/hub-consumer/consumer.py`).
- **Required / optional:** required. The consumer has nothing to do without the hub.
- **Retry in code:** **none.** `run()` opens exactly one `websockets.connect` (`consumer.py:48`) with no loop
  around it. The entry point catches only `KeyboardInterrupt` (`consumer.py:157-161`). A refused connection or a
  closed socket therefore ends the process with an uncaught exception. A 30 s receive timeout only prints
  `no data for 30s` and keeps waiting on the same socket (`consumer.py:86-90`).
- **What recovers it:** Docker's `restart: unless-stopped` (`compose.yaml:183`). Docker restarts the container
  whatever the exit code. Docker documents a growing delay between restarts; this was not measured here. Because
  `depends_on` is only `service_started`, a cold `docker compose --profile demo up` can start the consumer before
  the hub listens. The first run may then exit and be restarted (*inferred*). Run natively
  (`python consumer.py`), it simply exits.
- See [Example hub consumer](../services/hub-consumer-example.md).

### 9. Hub → OSM-compatible tile server

- **Why:** backgrounds for the hub's rendered map views, and the console's tile proxy `/api/tiles/<z>/<x>/<y>.png`
  (`services/camera-hub/web.py:110-128`). Provider from `MAP_TILE_PROVIDER` (Compose default `osm`) or
  `OSM_TILE_URL`, with identification `OSM_USER_AGENT` (`mapview.py:67-84`).
- **Required / optional:** optional. `MAP_OFFLINE=1` never fetches (`app.py:74`, `mapview.py:234-241`).
- **Retry:** no loop. `TileCache.get` (`mapview.py:218-314`) makes one request per tile, timeout 20 s
  (`mapview.py:148`). Tiles are cached on disk under `STATE_DIR/map/tiles` (`app.py:130`, `mapview.py:446`), with
  ETag/Last-Modified revalidation. On a network error or an unexpected status, it returns the stale cached tile if
  there is one (`mapview.py:263-265`, `_stale` 316-324). On HTTP 403/429 it stops asking for `Retry-After` seconds,
  or 300 s by default (`mapview.py:274-290`). With the OSM provider and no user agent, it never requests
  (`mapview.py:246-247`).
- **When the server is unavailable:** cached tiles are served. When the hub has no tile, the proxy redirects the
  browser to the upstream tile (HTTP 302, `web.py:120-124`). When the hub cannot fetch tiles at all, the console
  loads them directly (`tile_proxy` flag `web.py:94`, `static/app.js:851-861`).
- **Recovery:** automatic on the next request after the back-off window.

### 10. Browser → CDNs (dashboard page; hub console)

- **What the dashboard page loads from outside** (`services/dashboard/templates/index.html`): Google Fonts
  (lines 9-11), MapLibre GL 4.7.1 from unpkg (14, 182), deck.gl 9.0.38 from unpkg (183) and the Socket.IO client
  4.7.5 from `cdn.socket.io` (184). At run time it also loads the Carto dark-matter style
  (`static/js/dashboard.js:14`), AWS terrarium DEM tiles (`dashboard.js:17`, `config.py:31-33`) and, by default,
  a public GeoServer WMS (`config.py:24`).
- **Hub console:** Leaflet 1.9.4 from unpkg (`services/camera-hub/templates/dashboard.html:7`, `285`).
- **Required / optional:** the map is created only from the Socket.IO `snapshot` handler
  (`dashboard.js:1123-1133`). Without the Socket.IO, MapLibre or deck.gl scripts the dashboard therefore shows no
  map and no live updates (*inferred*). Fonts are optional; the CSS has fallbacks (`system-ui`, `sans-serif`,
  `monospace`, `static/css/dashboard.css:35,63,79`).
- **Retry:** only the browser's own. Reload the page once the CDN is reachable. No offline bundle exists.

### 11. detector-demo → mock-hub / mock-dashboard (profile `detector-demo`)

- **Why:** try the detector with no cameras. `mock-hub` runs `tools/mock_hub/run.py --host 0.0.0.0` (default port
  8765, `services/detector/tools/mock_hub/run.py:76-77`). `mock-dashboard` runs
  `tools/mock_dashboard.py --host 0.0.0.0 --demo-scene` (port 5000, `tools/mock_dashboard.py:245-248`), published
  on host port `${MOCK_DASHBOARD_PORT:-5001}`. Both use build target `demo` (`services/detector/Dockerfile:39-40`).
- **Ordering:** `detector-demo` depends on both with `service_started` (`compose.yaml:248-250`).
- **Retry:** the same detector code as sections 3 and 4.
- **Restart:** none of the three has a restart policy. A crashed mock stays down while `detector-demo` keeps
  retrying, up to every 30 s. Start it again with `docker compose --profile detector-demo up -d mock-hub` (or
  `mock-dashboard`).

### 12. Hub console (browser) → hub websocket

- `connectWs` (`services/camera-hub/static/app.js:140-168`) retries after 1 s, doubling up to 15 s (lines 138,
  161-162). The delay resets on open (line 149). On open it subscribes `"*"` with `payload: "none"` and asks for the
  list. The address comes from `WS_PUBLIC_URL`, or by default the page's host name and `WS_PORT`
  (`app.js:130-135`).

## Other things the services need at start

- **hub:** named volume `hub-state` (resolves to `camera-hub_hub-state`; Compose prints a non-fatal "created for
  project camera-hub" warning). The bind mount `./infra/cameras` must also be present. Neither is a service
  dependency. See [Docker Compose architecture](../operations/docker-compose-architecture.md).
- **pi-mock-1/2:** single-file bind mounts `infra/cameras/source_mp4/camera_2.mp4` / `camera_3.mp4` and
  `services/camera-node/pose_mock_*.json`. All exist in the checkout (verified).
- **detector:** `services/detector/config.yaml`, read once at start. After an edit, run
  `docker compose up -d --force-recreate detector` (comment in `compose.yaml`).

## Cold start, step by step (*inferred*, timings not measured)

1. `docker compose up -d` creates `custodes_default` and attaches the existing `hub-state` volume.
2. Compose starts `hub`, `pi-mock-1` and `pi-mock-2` (no ordering between them). It starts `dashboard` and
   `detector` as soon as the hub *container* has started.
3. The dashboard and detector may try `ws://hub:8765` before the hub listens. They get a refused connection and retry
   (dashboard every 5 s; detector after 1, 2, 4 … s).
4. The hub restores `scenes.json`, imports descriptors and starts its sources (`app.py:135-139`), then opens
   8765 and 8080. Remote cameras whose node is not up yet back off up to 30 s.
5. Steady state follows within the back-off caps: about 5 s for the dashboard and up to 30 s for the detector and
   for each remote camera after its peer becomes reachable.

## Known limitations (implemented behaviour)

- The consumer has no reconnect loop. It depends on the Docker restart policy.
- File cameras in state `error` never retry by themselves.
- Dashboard video cards do not retry a failed MJPEG stream.
- After `sync_restart`, existing hub websocket subscriptions may stay bound to stopped sources (*inferred*).
- The hub health check proves only that HTTP answers, not that any camera is live.
- `services/skysim/scenes/scene-1.json` uses `ws://127.0.0.1:600x`, which only a hub on the host can reach.
- The dashboard and the hub console need public CDNs in the browser.
- `mock-hub`, `mock-dashboard` and `detector-demo` have no restart policy.

## Proposed (not implemented)

- Give `consumer.py` a reconnect loop like the dashboard's, or document the Docker restart as the intended
  design. Until then, `depends_on: hub: condition: service_healthy` would help the consumer at startup only.
- Do **not** switch the dashboard or detector to `service_healthy`: their own reconnect loops already cover
  startup and hub restarts.
- Optional retry for dashboard MJPEG cards; vendored front-end assets for offline use.
- Track in [Backlog](../tasks/backlog.md).

## Unverified

- Real cold-start timings on host ports with the real `hub-state` volume. The full stack was verified only through
  the isolated overlay (`infra/compose.isolated.yaml`, `tests/smoke/compose-smoke.sh`).
- Docker's restart delay for the consumer, and whether a cold `--profile demo` start actually triggers it.
- `docker compose up --wait` against this project.
- Browser behaviour with CDNs blocked.
- Compose's handling of a missing bind-mount source (all sources exist in the checkout).

## Evidence

`compose.yaml`; `docker compose --profile '*' config` (2026-11-01); `services/camera-hub/{app.py,web.py,registry.py,hub_ws.py,store.py,mapview.py}`;
`services/camera-hub/sources/{base.py,remote_source.py,file_source.py}`; `services/camera-hub/static/app.js`;
`services/dashboard/{hub_client.py,app.py,config.py,templates/index.html,static/js/dashboard.js}`;
`services/detector/{config.yaml,detector/hub_client.py,detector/config.py,detector/service.py,detector/outputs/base.py,detector/outputs/dashboard.py}`;
`services/hub-consumer/consumer.py`; `services/detector/tools/{mock_hub/run.py,mock_dashboard.py}`;
`services/*/Dockerfile` (HEALTHCHECK lines).

Related: [System overview](system-overview.md) · [Component map](component-map.md) ·
[Service dependency map (before the reorganization)](service-dependency-map.md) ·
[Interface inventory](interface-inventory.md) ·
[Docker Compose architecture](../operations/docker-compose-architecture.md) ·
[Startup scenarios](../operations/startup-scenarios.md) · [Docker commands](../operations/docker-commands.md) ·
[ADR 0001: single root Compose project](../decisions/0001-single-root-compose-project.md).
