/* Camera hub console.

   Scenes are the top level object: a cube of watched space anchored to a GPS
   position, drawn as a square on the map. Cameras live inside a scene and are
   drawn with a real field of view wedge, so "where is it looking" is a shape
   rather than a number to interpret.

   Pixels come over MJPEG (an <img> handles that for free). Timestamps come over
   the same websocket API a consumer container would use, subscribed with
   payload "none" so we get frame headers without the JPEG bytes. */

const S = window.HUB_SETTINGS || {};

const state = {
  scenes: [],
  cameras: [],
  videos: [],
  byId: {},
  selectedScene: null,
  selectedCamera: null,
  telemetry: {},
  // Pause is a state the operator set, not a property of a DOM node. Keeping
  // it here means it survives a card being rebuilt, a camera restart, or a new
  // camera appearing: nothing resumes until Resume all is pressed.
  pausedAll: false,
  pausedCams: new Set(),
  wide: false,
  showCones: true,
  mapMode: "live",
  camKind: "remote",
  editingCamera: null,
  jsonCamera: null,      // uid whose JSON view is open, if any
  jsonView: "node",      // "node" (what a Pi needs) | "full" (all the hub knows)
  pendingBounds: null,
  drawing: false,
  picking: null, // "position" | "aim"
  map: null,
  layers: null,
  fitted: false,
};

/* ----------------------------- small helpers ---------------------------- */
const $ = sel => document.querySelector(sel);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* One place decides whether a dialog is up, so the map can be pushed behind it. */
function syncModalOpen() {
  const open = [...document.querySelectorAll(".modal")].some(m => !m.classList.contains("hidden"));
  document.body.classList.toggle("modal-open", open);
}

function toast(message, kind = "") {
  const t = el("div", "toast " + kind, message);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), 5200);
}

function isoOf(ts) {
  return new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 23) + "Z";
}

async function api(path, options = {}) {
  /* "Cannot reach the hub" and "the hub answered with an error" are different
     problems with different fixes, so they are not collapsed into one message.
     A rejected fetch is a network failure; a bad status is the server talking. */
  let res;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  } catch (e) {
    const err = new Error(e.message || "network error");
    err.unreachable = true;
    throw err;
  }
  let body = null;
  try { body = await res.json(); } catch (e) { /* no body, or not JSON */ }
  if (!res.ok) {
    const err = new Error((body && body.error) || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return body;
}

/* ------------------------------- hub clock ------------------------------ */
/* Measured as a round trip, the same way the hub measures its offset to a Pi.
   A one way reading is wrong by the network latency, enough to show frames as
   arriving before they were taken. */
let clockSkew = 0;
let clockRtt = null;
let bestRtt = Infinity;
const pending = new Map();

function syncClock(rounds = 5) {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  bestRtt = Infinity;
  for (let i = 0; i < rounds; i++) {
    setTimeout(() => {
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      const t1 = Date.now() / 1000;
      pending.set(t1, true);
      ws.send(JSON.stringify({ op: "ping", t: t1 }));
    }, i * 60);
  }
}

function onPong(msg) {
  if (!pending.delete(msg.t)) return;
  const t4 = Date.now() / 1000;
  const rtt = t4 - msg.t;
  if (rtt < bestRtt) {
    bestRtt = rtt;
    clockRtt = rtt;
    clockSkew = msg.server_time - (msg.t + t4) / 2;
  }
}

setInterval(() => {
  const now = Date.now() / 1000 + clockSkew;
  $("#clockIso").textContent = new Date(now * 1000).toISOString().slice(11, 23) + "Z";
  $("#clockEpoch").textContent = now.toFixed(3);
}, 100);

/* ------------------------------- websocket ------------------------------ */
function wsUrl() {
  const configured = S.ws_public_url || "";
  if (/^wss?:\/\/(?!<)/.test(configured)) return configured;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.hostname}:${S.ws_port || 8765}`;
}

let ws = null;
let wsRetry = 1000;

function connectWs() {
  const url = wsUrl();
  $("#connWs").textContent = url;
  ws = new WebSocket(url);
  ws.binaryType = "arraybuffer";

  ws.onopen = () => {
    $("#wsState").className = "ws-state up";
    $("#wsLabel").textContent = "telemetry";
    wsRetry = 1000;
    syncClock();
    ws.send(JSON.stringify({ op: "subscribe", cameras: "*", payload: "none" }));
    // Scenes and cameras come down this socket too. It is the same asyncio task
    // that publishes the change, so an edit shows here as fast as the hub knows
    // about it — and it keeps working when the HTTP side is busy serving feeds.
    askList();
  };
  ws.onclose = () => {
    listPending = false;          // the next connection asks again
    $("#wsState").className = "ws-state down";
    $("#wsLabel").textContent = "reconnecting";
    setTimeout(connectWs, wsRetry);
    wsRetry = Math.min(wsRetry * 2, 15000);
  };
  ws.onerror = () => ws.close();
  ws.onmessage = ev => {
    if (typeof ev.data === "string") return onControl(JSON.parse(ev.data));
    onFrameHeader(ev.data);
  };
}

/* Ask the hub for the full picture over the websocket. Coalesced: a scene edit
   fires several registry events in a row and one answer covers them all. */
let listPending = false;
let listTimer = null;
function askList() {
  if (!ws || ws.readyState !== WebSocket.OPEN || listPending) return;
  listPending = true;
  ws.send(JSON.stringify({ op: "list" }));
  // If an answer never comes (a dropped socket, a hub restart mid-flight), the
  // flag must not latch: a console that has stopped asking looks exactly like
  // a hub that has stopped changing.
  clearTimeout(listTimer);
  listTimer = setTimeout(() => { listPending = false; }, 5000);
}

function onControl(msg) {
  switch (msg.op) {
    case "pong": onPong(msg); break;
    case "cameras": listPending = false; clearTimeout(listTimer); applyLive(msg); break;
    case "registry_event": askList(); break;
    case "error": toast(msg.message, "error"); break;
  }
}

/* Scenes and cameras straight off the websocket. Everything else the console
   shows (video list, pause state, basemap warning) is not per-camera and keeps
   coming from /api/state on its slower loop. */
function applyLive(msg) {
  if (!Array.isArray(msg.cameras) || !Array.isArray(msg.scenes)) return;
  state.scenes = msg.scenes;
  state.cameras = msg.cameras;
  if (state.selectedCamera && !msg.cameras.some(c => c.uid === state.selectedCamera)) {
    state.selectedCamera = null;
    document.body.classList.remove("has-selection");
  }
  state.byId = {};
  state.scenes.forEach(sc => (state.byId[sc.scene_id] = sc));
  paintCounters();
  renderTree();
  renderFeeds();
  renderMap();
  refreshCameraJson();      // an open JSON view follows the camera
  scheduleStaticMap();      // a rendered view must not stay stale either
}

function paintCounters() {
  $("#cScenes").textContent = state.scenes.length;
  $("#cCameras").textContent = state.cameras.length;
  $("#cLive").textContent = state.cameras.filter(c => c.stream.state === "live").length;
  $("#noScenes").classList.toggle("hidden", state.scenes.length > 0);
  $("#emptyState").classList.toggle("hidden", state.cameras.length > 0 || state.scenes.length === 0);
}

function onFrameHeader(buffer) {
  const view = new DataView(buffer);
  const headerLen = view.getUint32(0);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, headerLen)));
  state.telemetry[header.camera_id] = header;
  paintTimebase(header);
}

/* --------------------------- the timebase strip -------------------------- */
function paintTimebase(h) {
  const node = document.getElementById(`tb-${h.camera_id}`);
  if (!node) return;
  const now = Date.now() / 1000 + clockSkew;
  const age = (now - h.ts) * 1000;
  const err = h.ts_error != null ? ` ±${(h.ts_error * 1000).toFixed(1)} ms` : "";

  node.querySelector(".v-iso").textContent = isoOf(h.ts);
  node.querySelector(".v-epoch").textContent = h.ts.toFixed(3) + err;

  const ageNode = node.querySelector(".v-age");
  ageNode.textContent = `${Math.max(age, 0).toFixed(0)} ms` +
    (clockRtt != null ? ` (clock ±${(clockRtt / 2 * 1000).toFixed(0)} ms)` : "");
  ageNode.classList.toggle("stale", age > 2000);

  const src = node.querySelector(".v-src");
  src.textContent = h.ts_source + (h.ts_device ? ` (device ${h.ts_device.toFixed(3)})` : "");
  src.className = "v-src src-" + h.ts_source;

  node.querySelector(".v-seq").textContent =
    `${h.seq}  ·  ${h.width}×${h.height}  ·  ${((h.frame_bytes || h.payload_bytes) / 1024).toFixed(0)} KB` +
    (h.media_pts != null ? `  ·  pts ${h.media_pts.toFixed(2)}s` : "");
}

/* -------------------------------- state --------------------------------- */
async function loadState() {
  let data;
  try {
    data = await api("/api/state");
  } catch (e) {
    toast(
      e.unreachable
        ? "Cannot reach the hub: " + e.message
        : `The hub answered with an error (${e.message}) — check its log`,
      "error"
    );
    return;
  }
  state.scenes = data.scenes;
  state.cameras = data.cameras;
  state.videos = data.videos || [];
  state.byId = {};
  state.scenes.forEach(s => (state.byId[s.scene_id] = s));

  paintCounters();

  // The hub answered, but could not produce part of it. Better to name the
  // broken piece than to let the page look quietly correct.
  if (data.degraded && String(data.degraded) !== state.lastDegraded) {
    state.lastDegraded = String(data.degraded);
    toast("Hub reported a problem: " + data.degraded.join("; "), "error");
    console.warn("degraded fields from /api/state:", data.degraded);
  } else if (!data.degraded) {
    state.lastDegraded = null;
  }

  // A blocked tile server is easy to miss in a log, and the rendered views
  // just look empty, so say it once where the maps are.
  if (data.map_warning && data.map_warning !== state.mapWarning) {
    state.mapWarning = data.map_warning;
    toast("Basemap: " + data.map_warning.split(". ")[0], "error");
  }
  const warn = $("#mapWarning");
  if (warn) {
    warn.textContent = data.map_warning || "";
    warn.classList.toggle("hidden", !data.map_warning);
  }

  if (typeof data.all_paused === "boolean" && data.all_paused !== state.pausedAll
      && state.pausedCams.size === 0) {
    state.pausedAll = data.all_paused;
    syncPauseButton();
  }

  if (data.last_sync_restart) {
    const ago = Date.now() / 1000 + clockSkew - data.last_sync_restart;
    $("#syncNote").textContent = ago > 0 && ago < 86400
      ? `mp4 feeds synced ${ago < 60 ? Math.round(ago) + "s" : Math.round(ago / 60) + "m"} ago`
      : "";
  }

  renderTree();
  renderFeeds();
  renderMap();
  refreshCameraJson();
  refreshConsumers();
}

function refreshConsumers() {
  api("/api/consumers").then(d => {
    $("#consumerList").innerHTML = d.consumers.length
      ? d.consumers.map(c => `${esc(c.peer || c.client_id)} · ${c.subscriptions.length} feed(s) · ${c.frames_sent} frames`).join("<br>")
      : "No consumer connected.";
  }).catch(() => {});
}

function camerasOfScene(sceneId) {
  return state.cameras.filter(c => c.scene_id === sceneId);
}

/* ------------------------------ scene tree ------------------------------ */
function renderTree() {
  const tree = $("#sceneTree");
  const open = new Set(
    [...tree.querySelectorAll(".scene-actions:not(.hidden)")].map(n => n.dataset.scene)
  );
  tree.innerHTML = "";
  for (const scene of state.scenes) {
    const cams = camerasOfScene(scene.scene_id);
    const group = el("div", "scene-group");
    if (state.selectedScene === scene.scene_id) group.classList.add("selected");
    group.style.setProperty("--scene", scene.colour);

    const head = el("div", "scene-head");
    head.appendChild(el("span", "swatch"));
    const title = el("div", "scene-title");
    title.appendChild(el("span", "name", scene.name || scene.scene_id));
    title.appendChild(el("span", "meta", `${Math.round(scene.size)} m cube · ${cams.length} camera(s)`));
    head.appendChild(title);

    /* An inline, always-reachable action row. The previous version put a menu
       on document.body and dismissed it from a deferred document listener,
       which was timing dependent and could vanish before it was seen. */
    const toggle = el("button", "btn tiny", "Actions ▾");
    toggle.title = "Scene actions";
    head.appendChild(toggle);
    head.onclick = ev => { if (ev.target !== toggle) selectScene(scene.scene_id); };
    group.appendChild(head);

    const actions = el("div", "scene-actions hidden");
    actions.dataset.scene = scene.scene_id;
    const act = (label, fn, cls = "") => {
      const b = el("button", "btn tiny " + cls, label);
      b.onclick = ev => { ev.stopPropagation(); fn(); };
      return b;
    };
    actions.append(
      act("+ Camera", () => openCameraModal(null, scene.scene_id), "primary"),
      act("Edit", () => openSceneModal(scene)),
      act("Sync mp4s", () => syncRestart(scene.scene_id)),
      act("Copy JSON", async () => {
        const d = await api(`/api/scenes/${scene.scene_id}/export`);
        navigator.clipboard.writeText(JSON.stringify(d, null, 2));
        toast(`Scene + ${cams.length} camera(s) copied`, "ok");
      }),
      act("3D", () => openScene3D(scene.scene_id)),
      act("Delete", () => deleteScene(scene), "danger"),
    );
    if (open.has(scene.scene_id)) {
      actions.classList.remove("hidden");
      toggle.textContent = "Actions ▴";
    }
    toggle.onclick = ev => {
      ev.stopPropagation();
      actions.classList.toggle("hidden");
      toggle.textContent = actions.classList.contains("hidden") ? "Actions ▾" : "Actions ▴";
    };
    group.appendChild(actions);

    const list = el("div", "scene-cams");
    if (!cams.length) {
      const add = el("button", "btn tiny ghost", "+ add a camera");
      add.onclick = ev => { ev.stopPropagation(); openCameraModal(null, scene.scene_id); };
      list.appendChild(add);
    }
    for (const cam of cams) {
      const item = el("div", `cam-item ${cam.stream.state}`);
      if (state.selectedCamera === cam.uid) item.classList.add("selected");
      const row1 = el("div", "row1");
      row1.appendChild(el("span", "id", cam.camera_id));
      row1.appendChild(el("span", `pill ${cam.stream.state}`, cam.stream.state));
      row1.appendChild(el("span", "kind", cam.kind === "remote" ? "live" : "mp4"));
      item.appendChild(row1);
      const row2 = el("div", "row2");
      row2.appendChild(el("span", "", cam.vertical
        ? "straight up"
        : `${cam.azimuth_deg.toFixed(0)}° · ${cam.elevation_deg.toFixed(0)}° up`));
      row2.appendChild(el("span", "", `fov ${cam.fov_degrees.toFixed(0)}°`));
      row2.appendChild(el("span", "", `${(cam.stream.fps || 0).toFixed(1)} fps`));
      if (cam.pose_source === "node") {
        const badge = el("span", "node-badge", "node");
        badge.title = "Pose reported by the node itself";
        row2.appendChild(badge);
      }
      item.appendChild(row2);
      item.onclick = ev => { ev.stopPropagation(); selectCamera(cam.uid); };
      list.appendChild(item);
    }
    group.appendChild(list);
    tree.appendChild(group);
  }
}

function selectScene(id) {
  state.selectedScene = state.selectedScene === id ? null : id;
  state.selectedCamera = null;
  renderTree();
  renderFeeds();
  const scene = state.byId[id];
  if (scene && state.map) {
    const pts = scene.ground_polygon;
    if (pts && pts.length) state.map.fitBounds(pts, { padding: [50, 50] });
  }
}

function selectCamera(uid) {
  state.selectedCamera = state.selectedCamera === uid ? null : uid;
  const cam = state.cameras.find(c => c.uid === uid);
  if (cam) state.selectedScene = cam.scene_id;
  // Dim everything else while one camera is selected, on the cards and on the
  // map, so "which one am I looking at" needs no hunting.
  document.body.classList.toggle("has-selection", !!state.selectedCamera);
  renderTree();
  renderFeeds();
  renderMap();
  const node = document.getElementById(`feed-${uid}`);
  if (node) node.scrollIntoView({ behavior: "smooth", block: "center" });
  if (cam && state.map) state.map.setView([cam.lat, cam.lon], Math.max(state.map.getZoom(), 14));
}

/* -------------------------------- feeds --------------------------------- */
function renderFeeds() {
  /* Incremental on purpose. Rebuilding the grid every poll would tear down each
     <img> and restart its MJPEG connection, which threw away the paused state a
     few seconds after pausing, and made every feed reconnect every 10 s. Cards
     are created once and only their text is refreshed. */
  const area = $("#feedArea");
  const scenes = state.selectedScene
    ? state.scenes.filter(s => s.scene_id === state.selectedScene)
    : state.scenes;
  const wanted = new Map();
  scenes.forEach(sc => camerasOfScene(sc.scene_id).forEach(c => wanted.set(c.uid, [c, sc])));

  // drop cards for cameras that are gone or filtered out
  area.querySelectorAll(".feed").forEach(card => {
    if (!wanted.has(card.dataset.uid)) card.remove();
  });
  // drop scene blocks that no longer hold anything
  area.querySelectorAll(".feed-block").forEach(block => {
    if (!scenes.some(sc => sc.scene_id === block.dataset.scene)) block.remove();
  });

  for (const scene of scenes) {
    const cams = camerasOfScene(scene.scene_id);
    let block = area.querySelector(`.feed-block[data-scene="${CSS.escape(scene.scene_id)}"]`);
    if (!cams.length) { if (block) block.remove(); continue; }

    if (!block) {
      block = el("section", "feed-block");
      block.dataset.scene = scene.scene_id;
      const head = el("div", "feed-block-head");
      head.appendChild(el("span", "swatch"));
      head.appendChild(el("h3"));
      head.appendChild(el("span", "meta"));
      block.appendChild(head);
      block.appendChild(el("div", "grid"));
      area.appendChild(block);
    }
    block.style.setProperty("--scene", scene.colour);
    block.querySelector("h3").textContent = scene.name || scene.scene_id;
    block.querySelector(".meta").textContent =
      `${Math.round(scene.size)} m cube · ${scene.origin.lat.toFixed(5)}, ${scene.origin.lon.toFixed(5)}`;

    const grid = block.querySelector(".grid");
    grid.classList.toggle("wide", state.wide);
    for (const cam of cams) {
      let card = grid.querySelector(`.feed[data-uid="${CSS.escape(cam.uid)}"]`);
      if (!card) {
        card = buildFeed(cam, scene);
        grid.appendChild(card);
      }
      refreshFeed(card, cam, scene);
    }
  }
  applyPause();
  Object.values(state.telemetry).forEach(paintTimebase);
}

/* Text only: never touches the <img>, so a paused feed stays paused. */
function refreshFeed(card, cam, scene) {
  card.classList.toggle("selected", state.selectedCamera === cam.uid);
  card.querySelector(".id").textContent = cam.camera_id;
  const state_pill = card.querySelector(".feed-state");
  if (state_pill) {
    state_pill.textContent = cam.stream.state;
    state_pill.className = `pill feed-state ${cam.stream.state}`;
  }
  card.querySelector(".geo-line").textContent = geoLine(cam, scene);
}

function geoLine(cam, scene) {
  const aim = cam.vertical ? "looking straight up"
    : cam.steep ? `bearing ${cam.azimuth_deg.toFixed(0)}°, steeply up ${cam.elevation_deg.toFixed(0)}°`
    : `bearing ${cam.azimuth_deg.toFixed(0)}°, ${cam.elevation_deg.toFixed(0)}° up`;
  return `${cam.lat.toFixed(6)}, ${cam.lon.toFixed(6)} · ${cam.alt.toFixed(0)} m · ` +
         `in ${scene.name || "scene"} · ` +
         `${aim} · fov ${cam.fov_degrees.toFixed(0)}°×${cam.fov_vertical_deg.toFixed(0)}°`;
}

function buildFeed(cam, scene) {
  const card = el("div", "feed");
  card.id = `feed-${cam.uid}`;
  card.dataset.uid = cam.uid;
  card.dataset.camera = cam.camera_id;

  const head = el("div", "feed-head");
  head.appendChild(el("span", "swatch"));
  head.appendChild(el("span", "id", cam.camera_id));
  head.appendChild(el("span", "pill feed-state", cam.stream.state));
  head.appendChild(el("span", "spacer"));

  const mk = (label, title, fn, cls = "btn small") => {
    const b = el("button", cls, label);
    if (title) b.title = title;
    b.onclick = ev => { ev.stopPropagation(); fn(b); };
    return b;
  };
  head.append(
    mk("Edit", "Change placement, aim or field of view", () => openCameraModal(cam)),
    mk("JSON", "Everything the hub knows about this camera, live", () => openCameraJson(cam.uid)),
    mk("Snapshot", "Download the current frame, named with its timestamp", () => downloadSnapshot(cam)),
    mk("Pause", "", () => togglePause(cam.uid)),
    /* Restarting an mp4 looks a lot like not restarting it, so the button says
       what it is doing rather than leaving you to guess from the picture. */
    mk("Restart", "Stop and start this source", async b => {
      const original = b.textContent;
      b.disabled = true;
      b.textContent = "Restarting…";
      try {
        await api(`/api/cameras/${encodeURIComponent(cam.uid)}/restart`, { method: "POST" });
        toast(
          isPaused(cam.uid)
            ? `${cam.camera_id} restarted — still paused`
            : `${cam.camera_id} restarted from the beginning`,
          "ok"
        );
        b.textContent = "Restarted";
        // A restart replaces the source, not the operator's intent: if this
        // feed was paused, it stays paused and only the still is refreshed.
        setTimeout(() => { loadState(); applyPause(); }, 800);
      } catch (e) {
        toast(e.message, "error");
      } finally {
        setTimeout(() => { b.disabled = false; b.textContent = original; }, 1600);
      }
    }),
    mk("Remove", "", () => removeCamera(cam), "btn small danger"),
  );
  card.appendChild(head);

  const video = el("div", "feed-video");
  const img = el("img");
  img.alt = `Live view from ${cam.camera_id}`;
  img.dataset.src = `/api/cameras/${encodeURIComponent(cam.uid)}/stream.mjpg`;
  // Born paused when everything is paused, rather than briefly streaming.
  if (isPaused(cam.uid)) {
    card.dataset.paused = "1";
    card.classList.add("paused");
    img.src = `/api/cameras/${encodeURIComponent(cam.uid)}/snapshot.jpg?t=${Date.now()}`;
  } else {
    img.src = img.dataset.src;
  }
  const ph = el("div", "placeholder", "waiting for the first frame");
  img.onload = () => ph.remove();
  img.onerror = () => { ph.textContent = "no signal"; };
  video.append(img, ph);
  card.appendChild(video);

  if (isPaused(cam.uid)) {
    const b = [...head.querySelectorAll("button")].find(x => x.textContent === "Pause");
    if (b) b.textContent = "Resume";
  }

  const tb = el("dl", "timebase");
  tb.id = `tb-${cam.uid}`;
  tb.innerHTML = `
    <dt>frame time</dt><dd class="iso v-iso">—</dd>
    <dt>epoch</dt><dd class="v-epoch">—</dd>
    <dt>age</dt><dd class="v-age">—</dd>
    <dt>source</dt><dd class="v-src">—</dd>
    <dt>frame</dt><dd class="v-seq">—</dd>`;
  card.appendChild(tb);

  card.appendChild(el("div", "geo-line", geoLine(cam, scene)));
  card.onclick = ev => { if (ev.target.tagName !== "BUTTON") selectCamera(cam.uid); };
  return card;
}

function isPaused(uid) {
  return state.pausedAll || state.pausedCams.has(uid);
}

async function serverPause(uid, paused) {
  // The source itself stops advancing, so a paused recording holds its frame
  // and a restart while paused sits on frame 0 until it is resumed.
  const path = uid
    ? `/api/cameras/${encodeURIComponent(uid)}/${paused ? "pause" : "resume"}`
    : `/api/cameras/${paused ? "pause-all" : "resume-all"}`;
  try {
    await api(path, { method: "POST" });
  } catch (e) {
    toast(e.message, "error");
  }
}

function togglePause(uid) {
  if (state.pausedAll) {
    // Resuming one camera out of a global pause turns the global pause off and
    // holds the rest, which is what "everything except this one" means.
    state.pausedAll = false;
    state.cameras.forEach(c => { if (c.uid !== uid) state.pausedCams.add(c.uid); });
    state.pausedCams.delete(uid);
    syncPauseButton();
  } else if (state.pausedCams.has(uid)) {
    state.pausedCams.delete(uid);
  } else {
    state.pausedCams.add(uid);
  }
  serverPause(uid, isPaused(uid));
  applyPause();
}

/* Bring every card in line with the paused state. Only touches an <img> when
   its state actually has to change, so a running feed is never restarted. */
function applyPause() {
  document.querySelectorAll(".feed").forEach(card => {
    const uid = card.dataset.uid;
    const img = card.querySelector("img");
    const want = isPaused(uid);
    const btn = [...card.querySelectorAll("button")].find(b => /Pause|Resume/.test(b.textContent));
    if (btn) btn.textContent = want ? "Resume" : "Pause";
    card.classList.toggle("paused", want);
    if (want === !!card.dataset.paused) return;   // already in the right state
    if (want) {
      card.dataset.paused = "1";
      img.src = `/api/cameras/${encodeURIComponent(uid)}/snapshot.jpg?t=${Date.now()}`;
    } else {
      delete card.dataset.paused;
      img.src = img.dataset.src + `?t=${Date.now()}`;
    }
  });
}

function syncPauseButton() {
  const b = $("#btnPauseAll");
  if (b) b.textContent = state.pausedAll ? "Resume all" : "Pause all";
}

async function downloadSnapshot(cam) {
  const res = await fetch(`/api/cameras/${encodeURIComponent(cam.uid)}/snapshot.jpg?t=${Date.now()}`);
  if (!res.ok) return toast("No frame available yet", "error");
  const ts = res.headers.get("X-Frame-Timestamp") || Date.now() / 1000;
  const blob = await res.blob();
  const a = el("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${cam.camera_id}_${Number(ts).toFixed(3)}.jpg`;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function removeCamera(cam) {
  if (!confirm(`Remove ${cam.camera_id}? Connected consumers stop receiving it immediately.`)) return;
  try {
    await api(`/api/cameras/${encodeURIComponent(cam.uid)}`, { method: "DELETE" });
    delete state.telemetry[cam.uid];
    toast(`${cam.camera_id} removed`, "ok");
    loadState();
  } catch (e) { toast(e.message, "error"); }
}

async function deleteScene(scene) {
  const cams = camerasOfScene(scene.scene_id);
  const warning = cams.length
    ? `Delete "${scene.name}" and its ${cams.length} camera(s)?`
    : `Delete "${scene.name}"?`;
  if (!confirm(warning)) return;
  try {
    await api(`/api/scenes/${scene.scene_id}`, { method: "DELETE" });
    if (state.selectedScene === scene.scene_id) state.selectedScene = null;
    toast("Scene deleted", "ok");
    loadState();
  } catch (e) { toast(e.message, "error"); }
}

async function syncRestart(sceneId) {
  try {
    const r = await api("/api/cameras/sync-restart", {
      method: "POST",
      body: JSON.stringify(sceneId ? { scene_id: sceneId } : {}),
    });
    if (!r.restarted.length) return toast(r.skipped || "No mp4 cameras to sync", "error");
    toast(`${r.restarted.length} mp4 feed(s) restarting together in ${r.in_s}s`, "ok");
    setTimeout(loadState, (r.in_s + 0.6) * 1000);
  } catch (e) { toast(e.message, "error"); }
}


/* ------------------------------ camera JSON ----------------------------- */
/* Every field the hub holds for one camera, as it comes off the wire. It stays
   open while you work and follows the camera: edit the aim, watch the numbers
   move. That is also the quickest way to see that an edit really landed. */

function cameraById(uid) {
  return state.cameras.find(c => c.uid === uid) || null;
}

/* What a Raspberry Pi node needs in its config file, and nothing else — the
   exact shape pi_camera_node.py reads (see pi/pose_mock_2.json). Copy this onto
   the node, restart nothing: the node re-reads the file when it changes. */
function nodeConfigOf(cam) {
  const round = (v, d = 6) => Number(Number(v).toFixed(d));
  return {
    gps_camera_position: [round(cam.lat), round(cam.lon), round(cam.alt, 1)],
    azimuth: round(cam.azimuth_deg, 1),
    elevation: round(cam.elevation_deg, 1),
    fov_degrees: round(cam.fov_degrees, 1),
    width: cam.width,
    height: cam.height,
    distance: Math.round(cam.range_m),
  };
}

function setJsonView(view) {
  state.jsonView = view;
  document.querySelectorAll("[data-jsonview]").forEach(t =>
    t.classList.toggle("active", t.dataset.jsonview === view));
  refreshCameraJson();
}

function openCameraJson(uid) {
  state.jsonCamera = uid;
  $("#jsonModal").classList.remove("hidden");
  syncModalOpen();
  setJsonView(state.jsonView);
}

function closeCameraJson() {
  state.jsonCamera = null;
  $("#jsonModal").classList.add("hidden");
  syncModalOpen();
}

function refreshCameraJson() {
  if (!state.jsonCamera) return;
  const cam = cameraById(state.jsonCamera);
  const body = $("#jsonBody");
  const title = $("#jsonTitle");
  if (!body || !title) return;
  if (!cam) {                       // deleted while the view was open
    title.textContent = "Camera gone";
    body.textContent = "This camera no longer exists on the hub.";
    return;
  }
  title.textContent = `${cam.camera_id} · ${cam.uid}`;

  if (state.jsonView === "node") {
    body.textContent = JSON.stringify(nodeConfigOf(cam), null, 2);
    $("#jsonHint").textContent =
      "The whole config a Raspberry Pi node needs: save it as the node's " +
      "config file (CONFIG_FILE / --config-file). The node re-reads it when it " +
      "changes, so re-aiming a camera needs no restart.";
    return;
  }

  /* cone and axis are dozens of generated coordinates: they drown the fields a
     person came to read. Kept, but folded to a summary. */
  const shown = { ...cam };
  if (Array.isArray(shown.cone)) shown.cone = `[${shown.cone.length} points — drawn on the map]`;
  if (Array.isArray(shown.axis)) shown.axis = `[2 points — drawn on the map]`;
  body.textContent = JSON.stringify(shown, null, 2);
  $("#jsonHint").textContent =
    "Everything the hub holds for this camera, live. The drawn cone and axis " +
    "are summarised — \u201cCopy with geometry\u201d puts the full arrays on the clipboard.";
}

async function copyCameraJson(full) {
  const cam = cameraById(state.jsonCamera);
  if (!cam) return;
  const node = state.jsonView === "node";
  const text = JSON.stringify(node ? nodeConfigOf(cam) : cam, null, 2);
  try {
    await navigator.clipboard.writeText(text);
    toast(node ? "Node config copied — save it as the Pi's config file"
               : full ? "Full camera JSON copied" : "Camera JSON copied", "ok");
  } catch (e) {
    toast("Could not copy: " + e.message, "error");
  }
}

/* --------------------------- rendered map views -------------------------- */
/* A render costs real work on the hub, so a burst of edits redraws once. */
let staticMapTimer = null;
function scheduleStaticMap() {
  if (state.mapMode === "live") return;
  clearTimeout(staticMapTimer);
  staticMapTimer = setTimeout(refreshStaticMap, 600);
}

/* --------------------------------- map ---------------------------------- */
function initMap() {
  if (typeof L === "undefined") {
    $("#map").innerHTML =
      '<div style="padding:40px;text-align:center;color:#7488a3">Leaflet could not load. Use the rendered views instead.</div>';
    return;
  }
  state.map = L.map("map", {
    zoomControl: true,
    // Redraw once the pan settles instead of on every animation frame: the
    // map arrives sooner and asks for far fewer tiles on the way.
    preferCanvas: true,
  }).setView([47.9, 1.9], 12);

  /* Tiles normally go through the hub's own proxy, so the browser and the
     rendered views share one on-disk cache. That only helps while the hub can
     actually fetch tiles. When it cannot (no OSM_USER_AGENT, offline, backed
     off), every proxied tile is a request to the hub that ends in a redirect
     to the tile server: two round trips each, dozens per pan, all queueing on
     the hub's worker threads. Then we go straight to the source. */
  const direct = !S.tile_proxy && S.tile_url;
  L.tileLayer(direct ? S.tile_url : "/api/tiles/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: S.tile_attribution || "&copy; OpenStreetMap contributors",
    updateWhenZooming: false,
    keepBuffer: 3,
    crossOrigin: true,
  }).addTo(state.map);
  if (direct) {
    console.info("hub cannot serve tiles itself; loading them directly from", S.tile_url);
  }
  state.layers = L.layerGroup().addTo(state.map);
  state.map.on("click", onMapClick);
  installDrawHandlers();
}

function renderMap() {
  if (!state.map || !state.layers) return;
  state.layers.clearLayers();
  const bounds = [];
  /* While picking, every drawn shape steps out of the way. Leaflet swallows a
     click that lands on an interactive layer, and the scene square covers the
     very ground you are trying to click, so picking a position or an aim point
     inside a scene did nothing at all. */
  const pickable = !state.picking;

  for (const scene of state.scenes) {
    const colour = scene.colour;
    const dim = state.selectedScene && state.selectedScene !== scene.scene_id;
    const square = scene.ground_polygon;

    if (square && square.length) {
      L.polygon(square, {
        color: colour,
        weight: dim ? 1 : 2,
        opacity: dim ? 0.35 : 0.95,
        fillOpacity: dim ? 0.03 : 0.08,
        dashArray: "6 4",
        interactive: pickable,
      }).addTo(state.layers).bindTooltip(
        `${esc(scene.name)} · ${Math.round(scene.size)} m cube`, { sticky: true }
      ).on("click", () => selectScene(scene.scene_id));
      square.forEach(p => bounds.push(p));
    }

    for (const cam of camerasOfScene(scene.scene_id)) {
      /* One camera selected: it gets the full-strength colour and everything
         else steps back, so the wedge you are working on is unmistakable. */
      const picked = state.selectedCamera === cam.uid;
      const faded = dim || (state.selectedCamera && !picked);

      /* Which way it looks and how wide. A camera pointing straight up has no
         bearing, so its wedge opens into a full disc, dashed to say so. */
      if (state.showCones && cam.cone && cam.cone.length > 2) {
        L.polygon(cam.cone, {
          color: picked ? "#ffffff" : colour,
          fillColor: colour,
          weight: picked ? 4 : 3,
          opacity: picked ? 1 : faded ? 0.28 : 0.85,
          fillOpacity: picked ? 0.45 : faded ? 0.05 : 0.22,
          dashArray: cam.vertical ? "8 6" : null,
          interactive: pickable,
        }).addTo(state.layers).bindTooltip(
          cam.vertical
            ? `${esc(cam.camera_id)} — straight up, ${Math.round(cam.range_m)} m`
            : `${esc(cam.camera_id)} — ${cam.fov_degrees.toFixed(0)}° at ` +
              `${cam.azimuth_deg.toFixed(0)}°, ${Math.round(cam.range_m)} m`,
          { sticky: true }
        );
      }
      // line from the camera to where its centre ray crosses that altitude
      if (cam.axis && cam.axis.length === 2) {
        const d = Math.abs(cam.axis[0][0] - cam.axis[1][0]) + Math.abs(cam.axis[0][1] - cam.axis[1][1]);
        if (d > 1e-7) {
          L.polyline(cam.axis, {
            color: picked ? "#ffffff" : colour,
            weight: picked ? 4 : 3,
            opacity: picked ? 1 : faded ? 0.3 : 0.9,
            dashArray: "8 5",
            interactive: false,     // a thin line is never a click target
          }).addTo(state.layers);
        }
      }

      const marker = L.marker([cam.lat, cam.lon], {
        icon: L.divIcon({
          className: "",
          html: `<div class="cam-marker${picked ? " active" : faded ? " faded" : ""}"
                      style="background:${colour};color:${colour}"></div>`,
          iconSize: [16, 16],
          iconAnchor: [8, 8],
        }),
        title: cam.camera_id,
        interactive: pickable,
      }).addTo(state.layers);

      marker.bindPopup(
        `<b class="mono">${esc(cam.camera_id)}</b><br>` +
        `<span class="small muted">${esc(scene.name)}</span><br>` +
        `<img src="/api/cameras/${encodeURIComponent(cam.uid)}/snapshot.jpg?t=${Date.now()}" ` +
        `alt="latest frame from ${esc(cam.camera_id)}" onerror="this.style.display='none'"><br>` +
        `<span class="mono small">${cam.lat.toFixed(5)}, ${cam.lon.toFixed(5)}<br>` +
        (cam.vertical ? "looking straight up"
                      : `bearing ${cam.azimuth_deg.toFixed(0)}°, ${cam.elevation_deg.toFixed(0)}° up`) +
        `<br>fov ${cam.fov_degrees.toFixed(0)}° × ${cam.fov_vertical_deg.toFixed(0)}°` +
        `<br>range ${Math.round(cam.range_m)} m` + "<br>" +
        `${cam.kind} · ${cam.stream.state} · ${(cam.stream.fps || 0).toFixed(1)} fps</span>`,
        { maxWidth: 260 }
      );
      marker.on("click", () => selectCamera(cam.uid));
      bounds.push([cam.lat, cam.lon]);
    }
  }

  if (bounds.length && !state.fitted) {
    state.map.fitBounds(bounds, { padding: [40, 40] });
    state.fitted = true;
  }
}

/* ---------------------------- drawing a scene ---------------------------- */
function installDrawHandlers() {
  const map = state.map;
  let origin = null;
  let rect = null;

  map.on("mousedown", ev => {
    if (!state.drawing) return;
    origin = ev.latlng;
    rect = L.rectangle([[origin.lat, origin.lng], [origin.lat, origin.lng]], {
      color: "#4dd0e1", weight: 2, dashArray: "5 4", fillOpacity: 0.12,
    }).addTo(map);
    map.dragging.disable();
  });

  map.on("mousemove", ev => {
    if (!state.drawing || !origin || !rect) return;
    // squared off live, so what is dragged is what gets created
    const dLat = ev.latlng.lat - origin.lat;
    const dLng = (ev.latlng.lng - origin.lng) * Math.cos(origin.lat * Math.PI / 180);
    const half = Math.max(Math.abs(dLat), Math.abs(dLng));
    const lat2 = origin.lat + Math.sign(dLat || 1) * half;
    const lng2 = origin.lng + Math.sign(dLng || 1) * half / Math.cos(origin.lat * Math.PI / 180);
    rect.setBounds([[origin.lat, origin.lng], [lat2, lng2]]);
  });

  map.on("mouseup", ev => {
    if (!state.drawing || !origin || !rect) return;
    const b = rect.getBounds();
    rect.remove();
    map.dragging.enable();
    const a = b.getSouthWest(), c = b.getNorthEast();
    origin = null;
    rect = null;
    stopDrawing();
    if (a.lat === c.lat && a.lng === c.lng) return;
    state.pendingBounds = [[a.lat, a.lng], [c.lat, c.lng]];
    openSceneModal(null, state.pendingBounds);
  });
}

function startDrawing() {
  if (!state.map) {
    // No interactive map (offline, or Leaflet blocked): typing the centre and
    // an edge length has to keep working, or scenes cannot be made at all.
    toast("Map unavailable — enter the coordinates instead");
    return openSceneModal(null, null);
  }
  setMapMode("live");
  state.drawing = true;
  $("#drawBanner").classList.remove("hidden");
  $("#map").classList.add("drawing");
}

function stopDrawing() {
  state.drawing = false;
  $("#drawBanner").classList.add("hidden");
  $("#map").classList.remove("drawing");
}

function onMapClick(ev) {
  if (!state.picking) return;
  const sceneId = $("#camScene").value;
  const scene = state.byId[sceneId];
  if (!scene) return;
  const world = latlonToScene(scene, ev.latlng.lat, ev.latlng.lng);

  if (state.picking === "position") {
    $("#camLat").value = ev.latlng.lat.toFixed(6);
    $("#camLon").value = ev.latlng.lng.toFixed(6);
    stopPicking(`Position set to ${ev.latlng.lat.toFixed(5)}, ${ev.latlng.lng.toFixed(5)} `
                + "— press Save changes to apply it");
    return;
  }

  // aim: bearing and distance from where the camera stands to where you clicked
  const here = latlonToScene(scene,
    parseFloat($("#camLat").value) || scene.origin.lat,
    parseFloat($("#camLon").value) || scene.origin.lon);
  const dx = world[0] - here[0], dy = world[1] - here[1];
  const distance = Math.round(Math.hypot(dx, dy));
  if (distance < 1) {
    stopPicking("That is where the camera stands — click the spot it should watch");
    return;
  }
  const az = (Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360;
  $("#camAz").value = az.toFixed(0);
  $("#camRange").value = distance;
  /* Elevation is deliberately left alone: these cameras watch a cube of sky,
     so the tilt is a decision, not something to infer from a ground click. */
  stopPicking(`Aim set: bearing ${az.toFixed(0)}°, range ${distance} m `
              + `(elevation stays ${$("#camEl").value || 0}°) — press Save changes`);
}

/* Mirror of Scene.latlon_to_world, so picking on the map agrees with the hub. */
function latlonToScene(scene, lat, lon) {
  const R = 6378137.0;
  const lat0 = scene.origin.lat, lon0 = scene.origin.lon;
  const north = (lat - lat0) * Math.PI / 180 * R;
  const east = (lon - lon0) * Math.PI / 180 * R * Math.cos(lat0 * Math.PI / 180);
  return [east, north, 0];
}

/* ------------------------------ scene modal ------------------------------ */
function openSceneModal(scene = null, bounds = null) {
  state.pendingBounds = bounds;
  state.editingScene = scene;
  $("#sceneModalTitle").textContent = scene ? "Edit scene" : "New scene";
  $("#btnSceneSave").textContent = scene ? "Save changes" : "Create scene";
  $("#sceneName").value = scene ? scene.name : "";
  $("#sceneColour").value = scene ? scene.colour : "#ffb02e";
  $("#sceneAlt").value = scene ? scene.origin.alt : 0;

  const manual = $("#sceneOriginFields");
  if (bounds) {
    const size = estimateSize(bounds);
    $("#sceneSize").value = Math.round(size);
    $("#sceneCenterZ").value = Math.round(size / 2);
    $("#sceneModalHint").textContent =
      `Drawn square: about ${Math.round(size)} m on a side, centred at ` +
      `${((bounds[0][0] + bounds[1][0]) / 2).toFixed(5)}, ${((bounds[0][1] + bounds[1][1]) / 2).toFixed(5)}.`;
    $("#sceneSize").disabled = true;
    manual.classList.add("hidden");
  } else if (scene) {
    $("#sceneSize").value = Math.round(scene.size);
    $("#sceneCenterZ").value = Math.round(scene.center[2]);
    $("#sceneLat").value = scene.origin.lat.toFixed(5);
    $("#sceneLon").value = scene.origin.lon.toFixed(5);
    $("#sceneModalHint").textContent = "Move or resize the cube by editing the values below.";
    $("#sceneSize").disabled = false;
    manual.classList.remove("hidden");
  } else {
    // typed rather than drawn
    const c = state.map ? state.map.getCenter() : { lat: 47.9, lng: 1.9 };
    $("#sceneLat").value = c.lat.toFixed(5);
    $("#sceneLon").value = c.lng.toFixed(5);
    $("#sceneSize").value = 2000;
    $("#sceneCenterZ").value = 1000;
    $("#sceneModalHint").textContent = "Give the centre of the cube and how wide it should be.";
    $("#sceneSize").disabled = false;
    manual.classList.remove("hidden");
  }
  $("#sceneModal").classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("#sceneName").focus();
}

function estimateSize(bounds) {
  const R = 6378137.0;
  const [[latA, lonA], [latB, lonB]] = bounds;
  const latC = (latA + latB) / 2;
  const dN = Math.abs(latB - latA) * Math.PI / 180 * R;
  const dE = Math.abs(lonB - lonA) * Math.PI / 180 * R * Math.cos(latC * Math.PI / 180);
  return Math.max(dN, dE);
}

async function saveScene() {
  const body = {
    name: $("#sceneName").value.trim(),
    colour: $("#sceneColour").value,
    altitude: parseFloat($("#sceneAlt").value) || 0,
    center_z: parseFloat($("#sceneCenterZ").value),
  };
  try {
    if (state.editingScene) {
      await api(`/api/scenes/${state.editingScene.scene_id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: body.name,
          colour: body.colour,
          size: parseFloat($("#sceneSize").value) || undefined,
          center: [0, 0, body.center_z],
          coords: {
            mode: "gps",
            origin: [
              parseFloat($("#sceneLat").value) || state.editingScene.origin.lat,
              parseFloat($("#sceneLon").value) || state.editingScene.origin.lon,
              body.altitude,
            ],
          },
        }),
      });
      toast("Scene updated", "ok");
    } else {
      const payload = { ...body };
      if (state.pendingBounds) {
        payload.bounds = state.pendingBounds;
      } else {
        const lat = parseFloat($("#sceneLat").value);
        const lon = parseFloat($("#sceneLon").value);
        const size = parseFloat($("#sceneSize").value);
        if (!isFinite(lat) || !isFinite(lon) || !(size > 0)) {
          return toast("Give a centre latitude, longitude and edge length", "error");
        }
        payload.size = size;
        payload.center = [0, 0, isFinite(body.center_z) ? body.center_z : size / 2];
        payload.coords = { mode: "gps", origin: [lat, lon, body.altitude] };
      }
      const created = await api("/api/scenes", { method: "POST", body: JSON.stringify(payload) });
      state.selectedScene = created.scene_id;
      toast(`Scene "${created.name}" created`, "ok");
    }
    closeSceneModal();
    state.fitted = false;
    loadState();
  } catch (e) { toast(e.message, "error"); }
}

function closeSceneModal() {
  $("#sceneModal").classList.add("hidden");
  syncModalOpen();
  state.pendingBounds = null;
  state.editingScene = null;
  $("#sceneSize").disabled = false;
}

/* ------------------------------ camera modal ----------------------------- */
function openCameraModal(cam = null, sceneId = null) {
  if (!state.scenes.length) return toast("Create a scene first", "error");
  state.editingCamera = cam;

  const select = $("#camScene");
  select.innerHTML = "";
  state.scenes.forEach(s => {
    const opt = el("option", "", `${s.name || s.scene_id} (${Math.round(s.size)} m)`);
    opt.value = s.scene_id;
    select.appendChild(opt);
  });
  select.value = cam ? cam.scene_id : (sceneId || state.selectedScene || state.scenes[0].scene_id);
  select.disabled = !!cam;

  const videos = $("#camVideo");
  videos.innerHTML = "";
  state.videos.forEach(v => {
    const opt = el("option", "", v);
    opt.value = v;
    videos.appendChild(opt);
  });
  if (!state.videos.length) videos.appendChild(el("option", "", "no files in source_mp4"));

  $("#camModalTitle").textContent = cam ? `Edit ${cam.camera_id}` : "Add a camera";
  $("#btnCamSave").textContent = cam ? "Save changes" : "Add camera";
  $("#camId").value = cam ? cam.camera_id : "";
  $("#camId").disabled = false;  // renaming allowed; names may repeat across scenes
  $("#camUrl").value = cam && cam.url ? cam.url : "";
  $("#camFps").value = cam && cam.fps ? cam.fps : "";
  $("#camQuality").value = cam && cam.quality ? cam.quality : "";
  $("#camFov").value = cam ? cam.fov_degrees : 60;
  const scene0 = state.byId[select.value];
  $("#camLat").value = cam ? cam.lat.toFixed(6) : (scene0 ? scene0.origin.lat.toFixed(6) : "");
  $("#camLon").value = cam ? cam.lon.toFixed(6) : (scene0 ? scene0.origin.lon.toFixed(6) : "");
  $("#camAlt").value = cam ? Math.round(cam.alt) : (scene0 ? Math.round(scene0.origin.alt) : 0);
  $("#camAz").value = cam ? Math.round(cam.azimuth_deg) : 0;
  $("#camEl").value = cam ? Math.round(cam.elevation_deg) : 0;
  $("#camRange").value = cam && cam.range_m ? Math.round(cam.range_m) : "";
  /* An empty box does not mean "no range", it means "let the scene decide".
     Say which number that is, so leaving it blank is an informed choice. */
  $("#camRange").placeholder = scene0
    ? `scene sized (~${Math.round(scene0.size / 2)} m)`
    : "scene sized";
  if (cam && cam.video) videos.value = cam.video;
  setCamKind(cam ? cam.kind : "remote");

  $("#camModal").classList.remove("hidden");
  document.body.classList.add("modal-open");
}

function setCamKind(kind) {
  state.camKind = kind;
  document.querySelectorAll("[data-camkind]").forEach(t =>
    t.classList.toggle("active", t.dataset.camkind === kind));
  $("#camRemoteFields").classList.toggle("hidden", kind !== "remote");
  $("#camFileFields").classList.toggle("hidden", kind !== "file");
}

async function saveCamera() {
  const sceneId = $("#camScene").value;
  const body = {
    kind: state.camKind,
    // GPS is what the hub stores, so it is what the dialog sends.
    gps: [
      parseFloat($("#camLat").value) || 0,
      parseFloat($("#camLon").value) || 0,
      parseFloat($("#camAlt").value) || 0,
    ],
    azimuth_deg: parseFloat($("#camAz").value) || 0,
    elevation_deg: parseFloat($("#camEl").value) || 0,
    fov_degrees: parseFloat($("#camFov").value) || 60,
    range_m: parseFloat($("#camRange").value) || null,
    fps: parseFloat($("#camFps").value) || null,
    quality: parseInt($("#camQuality").value, 10) || null,
  };
  if (state.camKind === "remote") {
    body.url = $("#camUrl").value.trim();
    if (!body.url && !state.editingCamera) return toast("Give the node address", "error");
  } else {
    /* Only send a file the folder actually holds. The select shows a
       placeholder line when source_mp4 is empty, and sending that as a
       filename made the hub reject the whole save — so an edit to the range or
       the aim vanished because of an unrelated missing video. */
    const chosen = $("#camVideo").value;
    if (state.videos.includes(chosen)) body.video = chosen;
    else if (!state.editingCamera) return toast("No video file to attach — put one in source_mp4", "error");
  }

  try {
    if (state.editingCamera) {
      body.camera_id = $("#camId").value.trim() || state.editingCamera.camera_id;
      const saved = await api(`/api/cameras/${encodeURIComponent(state.editingCamera.uid)}`, {
        method: "PATCH", body: JSON.stringify(body),
      });
      /* Read the result back rather than claiming success: what the hub says
         it stored is the only proof that a range or a bearing actually took. */
      toast(
        `${saved.camera_id} saved — bearing ${Math.round(saved.azimuth_deg)}°, ` +
        `${Math.round(saved.elevation_deg)}° up, fov ${Math.round(saved.fov_degrees)}°, ` +
        `range ${Math.round(saved.range_m)} m`,
        "ok"
      );
    } else {
      body.camera_id = $("#camId").value.trim();
      const created = await api(`/api/scenes/${sceneId}/cameras`, {
        method: "POST", body: JSON.stringify(body),
      });
      toast(`${created.camera_id} added`, "ok");
    }
    $("#camModal").classList.add("hidden");
    syncModalOpen();
    state.editingCamera = null;
    loadState();
  } catch (e) { toast(e.message, "error"); }
}

function pickOnMap(what) {
  state.picking = what;
  $("#camModal").classList.add("hidden");
  syncModalOpen();
  $("#map").classList.add("picking");
  setMapMode("live");
  renderMap();                    // redraw with the shapes out of the way
  showPickBanner(what);
}

/* A toast fades after five seconds; picking can take longer than that to line
   up, and a mode you cannot see you are in is a trap. This stays until you
   click, or press Escape, or press Cancel. */
function showPickBanner(what) {
  const banner = $("#pickBanner");
  if (!banner) return;
  $("#pickBannerText").textContent = what === "position"
    ? "Click where the camera stands."
    : "Click what the camera should look at — this sets its bearing and range.";
  banner.classList.remove("hidden");
}

function stopPicking(message) {
  state.picking = null;
  $("#pickBanner")?.classList.add("hidden");
  $("#map").classList.remove("picking");
  $("#camModal").classList.remove("hidden");
  document.body.classList.add("modal-open");
  renderMap();                    // shapes clickable again
  if (message) toast(message, "ok");
}

/* ----------------------------- rendered views ---------------------------- */
function setMapMode(mode) {
  state.mapMode = mode;
  document.querySelectorAll("[data-mapmode]").forEach(t =>
    t.classList.toggle("active", t.dataset.mapmode === mode));
  const live = mode === "live";
  $(".map-wrap").classList.toggle("hidden", !live);
  $("#staticMap").classList.toggle("hidden", live);
  if (live) setTimeout(() => state.map && state.map.invalidateSize(), 60);
  else refreshStaticMap();
}

function refreshStaticMap() {
  if (state.mapMode === "live") return renderMap();
  const img = $("#staticMap");
  const w = Math.min(Math.round(img.parentElement.clientWidth), 2000);
  const scene = state.selectedScene ? `&scene_id=${state.selectedScene}` : "";
  img.src = `/api/map/render.png?view=${state.mapMode}&w=${w}&h=${Math.round(w * 0.62)}&fresh=1${scene}&t=${Date.now()}`;
}

function openScene3D(sceneId = null) {
  if (!state.scenes.length) return toast("No scenes to render", "error");
  toast("Building the interactive scene, this takes a few seconds…");
  const w = window.open("", "_blank");
  const q = sceneId ? `&scene_id=${sceneId}` : "";
  fetch(`/api/map/scene.html?w=1400&h=900${q}`)
    .then(async res => {
      if (!res.ok) throw new Error(((await res.json()).error) || `HTTP ${res.status}`);
      return res.text();
    })
    .then(html => { w.document.write(html); w.document.close(); })
    .catch(e => { if (w) w.close(); toast(e.message, "error"); });
}

/* -------------------------------- wiring -------------------------------- */
function wire() {
  $("#btnNewScene").onclick = startDrawing;
  $("#btnCancelDraw").onclick = stopDrawing;
  $("#btnDrawManual").onclick = () => { stopDrawing(); openSceneModal(null, null); };
  $("#btnNewCamera").onclick = () => openCameraModal();
  $("#btnSyncRestart").onclick = () => syncRestart(null);

  $("#btnImport").onclick = async ev => {
    ev.target.disabled = true;
    try {
      const r = await api("/api/scenes/import", { method: "POST" });
      const failed = Object.entries(r.failed || {});
      const partial = Object.entries(r.partial || {});

      if (r.added.length) {
        toast(`Imported ${r.added.length} scene(s): ${r.added.join(", ")}`, "ok");
      }
      // A rejected camera is the common case — usually its mp4 is not in the
      // video folder — and it used to be silent, which looked like the import
      // simply ignoring the cameras. Say which one and why.
      for (const [where, why] of failed.slice(0, 3)) {
        toast(`${where}: ${why}`, "error");
      }
      for (const [file, reasons] of partial.slice(0, 2)) {
        toast(`${file}: imported, but ${reasons.length} camera(s) were skipped — ${reasons[0]}`, "error");
      }
      if (!r.added.length && !failed.length && !partial.length) {
        toast(
          r.skipped.length
            ? `Nothing new — ${r.skipped.length} file(s) are already loaded as scenes`
            : `No descriptor files found in the cameras folder`,
          r.skipped.length ? "ok" : "error"
        );
      }
      if (failed.length || partial.length) {
        console.warn("import problems:", { failed: r.failed, partial: r.partial,
                                           videoDir: r.video_dir, videosFound: r.videos });
        if (r.videos && !r.videos.length) {
          toast(`No video files in ${r.video_dir} — mp4 cameras need their file there`, "error");
        }
      }
      state.fitted = false;
      loadState();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      ev.target.disabled = false;
    }
  };

  $("#btnSceneSave").onclick = saveScene;
  $("#btnSceneCancel").onclick = closeSceneModal;
  $("#btnCamSave").onclick = saveCamera;
  $("#btnCamCancel").onclick = () => {
    $("#camModal").classList.add("hidden");
    syncModalOpen();
    state.editingCamera = null;
  };
  $("#btnPickPos").onclick = () => pickOnMap("position");
  $("#btnPickAim").onclick = () => pickOnMap("aim");

  $("#chkCones").onchange = ev => { state.showCones = ev.target.checked; renderMap(); };
  $("#btnMapRefresh").onclick = () => { state.fitted = false; refreshStaticMap(); renderMap(); };
  $("#btnScene3D").onclick = () => openScene3D(state.selectedScene);
  $("#btnMapDownload").onclick = () => {
    const mode = state.mapMode === "live" ? "3d" : state.mapMode;
    const a = el("a");
    a.href = `/api/map/render.png?view=${mode}&w=1800&h=1150&fresh=1` +
             (state.selectedScene ? `&scene_id=${state.selectedScene}` : "");
    a.download = `scenes_${mode}_${Math.floor(Date.now() / 1000)}.png`;
    a.click();
  };

  $("#btnPauseAll").onclick = async () => {
    state.pausedAll = !state.pausedAll;
    state.pausedCams.clear();   // the global switch overrides individual ones
    syncPauseButton();
    await serverPause(null, state.pausedAll);
    applyPause();
  };

  $("#btnDensity").onclick = ev => {
    state.wide = !state.wide;
    ev.target.textContent = state.wide ? "Smaller tiles" : "Larger tiles";
    document.querySelectorAll(".grid").forEach(g => g.classList.toggle("wide", state.wide));
  };

  $("#btnCopyWs").onclick = () =>
    navigator.clipboard.writeText(wsUrl()).then(() => toast("Address copied", "ok"));

  $("#btnCopySnippet").onclick = () => {
    const snippet =
`import asyncio, json, struct, websockets

async def main():
    async with websockets.connect("${wsUrl()}") as ws:
        print(json.loads(await ws.recv()))                  # welcome
        await ws.send(json.dumps({"op": "subscribe", "cameras": "*"}))
        while True:
            msg = await ws.recv()
            if isinstance(msg, str):
                print(json.loads(msg)); continue
            n = struct.unpack(">I", msg[:4])[0]
            header = json.loads(msg[4:4+n])
            jpeg = msg[4+n:]
            print(header["camera_id"], header["ts"], header["ts_source"], len(jpeg))

asyncio.run(main())`;
    navigator.clipboard.writeText(snippet).then(() => toast("Python snippet copied", "ok"));
  };

  document.querySelectorAll("[data-mapmode]").forEach(t => t.onclick = () => setMapMode(t.dataset.mapmode));
  document.querySelectorAll("[data-camkind]").forEach(t => t.onclick = () => setCamKind(t.dataset.camkind));

  document.querySelectorAll("[data-jsonview]").forEach(t => t.onclick = () => setJsonView(t.dataset.jsonview));
  $("#btnCancelPick").onclick = () => stopPicking("Picking cancelled");
  $("#btnJsonClose").onclick = closeCameraJson;
  $("#btnJsonCopy").onclick = () => copyCameraJson(false);
  $("#btnJsonCopyFull").onclick = () => copyCameraJson(true);

  document.addEventListener("keydown", ev => {
    if (ev.key !== "Escape") return;
    if (state.drawing) return stopDrawing();
    if (state.picking) return stopPicking("Picking cancelled");
    $("#sceneModal").classList.add("hidden");
    $("#camModal").classList.add("hidden");
    closeCameraJson();
    syncModalOpen();
  });
}

/* --------------------------------- boot --------------------------------- */
let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (state.map) state.map.invalidateSize();
    if (state.mapMode !== "live") refreshStaticMap();
  }, 250);
});

initMap();
wire();
connectWs();
loadState();

/* Scenes and cameras arrive over the websocket the moment they change. This
   loop is only for what that socket does not carry — the video list, the
   pause-all flag, the basemap warning, connected consumers. When the socket is
   down it is also the only thing keeping the page current, so it speeds up. */
setInterval(() => {
  const live = ws && ws.readyState === WebSocket.OPEN;
  const due = live ? 8000 : 2000;
  if (Date.now() - (state.lastPoll || 0) < due) return;
  state.lastPoll = Date.now();
  loadState();
}, 1000);
setInterval(() => Object.values(state.telemetry).forEach(paintTimebase), 500);
