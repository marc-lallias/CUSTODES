/* ============================================================================
   dashboard.js
   Owns the browser side:
     - MapLibre base map + deck.gl overlay
     - terrain (hills/mountains) and GeoServer WMS imagery (client-only toggles)
     - Socket.IO: layer toggles (client -> server) and live pushes (server ->
       client), kept in separate layer buckets so one never clobbers the other
     - the camera list: click to focus, play a clip pinned to the camera
     - the live-sphere demo controls

   Toggling never recreates the map, so the camera stays put across updates.
   ========================================================================== */

const CARTO_DARK = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";
const CENTER_FALLBACK = { longitude: -122.4194, latitude: 37.7749 };
const DEFAULT_DEM_URL =
  "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";

let map = null;          // MapLibre map (owns the camera/view state)
let overlay = null;      // deck.gl overlay added as a MapLibre control
let socket = null;
let appConfig = {};      // client config from the server snapshot

// The overlay accepts layers only once the base map style has loaded; queue
// any layers that arrive before then.
let mapReady = false;
let pendingLayers = null;

// Two buckets of deck.gl layers, merged on every redraw:
//   baseSpecs    – the toggle layers (frustums/overlap/voxels/rays/cameras)
//   dynamicSpecs – layers pushed from Python (the live sphere), keyed by id
let baseSpecs = [];
const dynamicSpecs = new Map();

// Cameras + their clips.
let cameras = [];              // [{id, name, position:[lng,lat,alt], color}]
let sceneCenter = null;        // last known scene centre, for "Fit scene"
let sceneView = null;
let voxelCellM = 10;           // detection-grid cell size, for the live-count note
let overlapMaxCount = 4;       // overlap "N+" clamp, to recover count from value in tooltips
let videoIndex = null;         // /api/videos response, once asked for
const videoCards = new Map();  // camera id -> {marker, card, video}

const rgb = (c) => `rgb(${(c || [240, 80, 80]).slice(0, 3).join(",")})`;

/* ------------------------------- Map setup ------------------------------ */
function initMap(view, center) {
  map = new maplibregl.Map({
    container: "map",
    style: CARTO_DARK,
    center: [center.longitude, center.latitude],
    zoom: view.zoom ?? 16,
    pitch: view.pitch ?? 0,
    bearing: view.bearing ?? 0,
    antialias: true,
    maxPitch: 85, // allow steep angles to appreciate terrain
  });

  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");

  // deck.gl renders on top of the base map and tracks its camera automatically.
  overlay = new deck.MapboxOverlay({
    layers: [],
    getTooltip: describeHover,
    onClick: handleDeckClick,
  });
  map.addControl(overlay);

  map.on("load", () => {
    mapReady = true;
    if (pendingLayers) {
      baseSpecs = pendingLayers;
      pendingLayers = null;
    }
    // Apply whatever environment toggles start checked (terrain on by default).
    applyEnvironmentFromControls();
    redraw();
  });
}

/* ----------------------------- Layer drawing ---------------------------- */
function setBaseLayers(specs) {
  if (mapReady) {
    baseSpecs = specs;
    redraw();
  } else {
    pendingLayers = specs; // flushed on map "load"
  }
}

function redraw() {
  if (!overlay) return;
  // Merge the two buckets, de-duplicating by layer id. A push-driven layer
  // (e.g. live "voxels") can arrive both in the connect snapshot's base layers
  // AND as a dynamic push; without this, deck.gl sees two layers with the same
  // id. Dynamic wins, since it's the freshest.
  const byId = new Map();
  for (const spec of baseSpecs) byId.set(spec.id, spec);
  for (const spec of dynamicSpecs.values()) byId.set(spec.id, spec);
  overlay.setProps({ layers: buildDeckLayers([...byId.values()]) });
}

/* -------------------------- Picking (hover/click) ----------------------- */
function describeHover({ object, layer }) {
  if (!object || !layer) return null;
  if (layer.id === "overlap") {
    // Overlap value is coverage normalised to [0,1] (count / maxCount); recover
    // the camera count for the tooltip.
    const n = Math.round((object.value ?? 0) * (overlapMaxCount || 4));
    return { text: `${n} camera${n === 1 ? "" : "s"} cover this cell` };
  }
  if (layer.id === "voxels") {
    return { text: `value ${(object.value ?? 0).toFixed(2)}` };
  }
  if (layer.id === "cameras" || layer.id === "cameras-dome") {
    return { text: `${object.name} — click to focus` };
  }
  return null;
}

function handleDeckClick({ object, layer }) {
  if (!object || !layer) return;
  if (layer.id === "cameras" || layer.id === "cameras-dome") {
    focusCamera(object.id);
  }
}

/* --------------------------- Camera navigation -------------------------- */
/** Fly to a scene centre. Used after an import and by "Fit scene". */
function flyToScene(center, view) {
  if (!map || !center) return;
  const go = () =>
    map.flyTo({
      center: [center.longitude, center.latitude],
      zoom: view?.zoom ?? 15.5,
      pitch: view?.pitch ?? 55,
      bearing: view?.bearing ?? 20,
      duration: 1800,
      essential: true, // survives prefers-reduced-motion
    });
  if (mapReady) go();
  else map.once("load", go);
}

/** Put a single camera in the middle of the viewport. */
function focusCamera(id) {
  const cam = cameras.find((c) => String(c.id) === String(id));
  if (!cam || !map) return;
  map.flyTo({
    center: [cam.position[0], cam.position[1]],
    zoom: Math.max(map.getZoom(), 17),
    pitch: 60,
    duration: 1200,
    essential: true,
  });
  markActiveRow(cam.id);
}

/* --------------------------- Terrain (relief) --------------------------- */
function setTerrain(on) {
  const SRC = "dem";
  const demUrl = appConfig?.terrain?.demUrl || DEFAULT_DEM_URL;

  if (on) {
    if (!map.getSource(SRC)) {
      map.addSource(SRC, {
        type: "raster-dem",
        tiles: [demUrl],
        tileSize: 256,
        maxzoom: 15,
        encoding: "terrarium",
      });
    }
    // Hillshade makes relief visible even looking straight down.
    if (!map.getLayer("hillshade")) {
      map.addLayer({
        id: "hillshade",
        type: "hillshade",
        source: SRC,
        paint: { "hillshade-exaggeration": 0.6 },
      });
    }
    map.setTerrain({ source: SRC, exaggeration: 1.3 });
  } else {
    map.setTerrain(null); // must clear terrain before the source is unused
    if (map.getLayer("hillshade")) map.removeLayer("hillshade");
    // Source kept for instant re-enable.
  }
  // NOTE: deck.gl objects use their own absolute altitude and do NOT drape onto
  // terrain. Over tall terrain, add the ground height to your z:
  //   const ground = map.queryTerrainElevation([lng, lat]) ?? 0;
  //   z = ground + heightAboveGround;
}

/* ----------------------- GeoServer WMS imagery -------------------------- */
function geoserverTileUrl(cfg) {
  // Built by hand so the {bbox-epsg-3857} token stays literal for MapLibre.
  return (
    `${cfg.wmsBaseUrl}?service=WMS&version=1.1.1&request=GetMap` +
    `&layers=${encodeURIComponent(cfg.layers)}&styles=` +
    `&format=image/png&transparent=true` +
    `&srs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}`
  );
}

function setGeoserver(on) {
  const SRC = "geoserver-wms";
  const LYR = "geoserver-wms-layer";
  const cfg = appConfig?.geoserver;

  if (on) {
    if (!cfg?.wmsBaseUrl || !cfg?.layers) {
      console.warn("GeoServer WMS not configured (see config.py).");
      return;
    }
    if (!map.getSource(SRC)) {
      map.addSource(SRC, { type: "raster", tiles: [geoserverTileUrl(cfg)], tileSize: 256 });
    }
    if (!map.getLayer(LYR)) {
      map.addLayer({ id: LYR, type: "raster", source: SRC, paint: { "raster-opacity": 0.7 } });
    }
  } else {
    if (map.getLayer(LYR)) map.removeLayer(LYR);
    if (map.getSource(SRC)) map.removeSource(SRC);
  }
}

function applyEnvironmentFromControls() {
  const terrain = document.querySelector('[data-view="terrain"]');
  const geoserver = document.querySelector('[data-view="geoserver"]');
  if (terrain) setTerrain(terrain.checked);
  if (geoserver) setGeoserver(geoserver.checked);
}

/* ---------------------------- Toggle syncing ---------------------------- */
/* These mirror server state onto the checkboxes. They are called from every
   socket handler, so if they throw, everything after them in that handler is
   skipped — which is exactly how the post-import flyTo used to get lost. */

function syncToggles(state) {
  if (!state) return;
  document.querySelectorAll("[data-layer]").forEach((cb) => {
    const name = cb.dataset.layer;
    if (name in state) cb.checked = Boolean(state[name]);
  });
}

function syncSphereToggle(running) {
  const cb = document.querySelector('[data-action="sphere"]');
  if (cb) cb.checked = Boolean(running);
}

/* ------------------------------ Overlap legend -------------------------- */
function renderOverlapLegend(meta) {
  const box = document.getElementById("overlap-legend");
  const note = document.getElementById("overlap-note");
  if (!box) return;

  if (!meta || !meta.available || !meta.legend) {
    box.innerHTML = "";
    if (note) note.textContent = "This scene has no frustum volumes to analyse.";
    return;
  }
  if (typeof meta.max_count === "number") overlapMaxCount = meta.max_count;

  box.innerHTML = "";
  meta.legend.forEach((step) => {
    const item = document.createElement("span");
    item.className = "legend__item";
    const sw = document.createElement("span");
    sw.className = "legend__swatch";
    sw.style.background = rgb(step.color); // full strength: alpha 0.07 would vanish here
    const lb = document.createElement("span");
    lb.textContent = step.label;
    item.append(sw, lb);
    box.appendChild(item);
  });

  if (note) {
    const cell = meta.cell_m >= 1 ? Math.round(meta.cell_m) : meta.cell_m;
    const floor = meta.min_count > 1 ? ` · ${meta.min_count}+ only` : "";
    note.textContent =
      `cameras per ${cell} m cell · ${meta.voxels.toLocaleString()} cells${floor}`;
  }
}

// Detection-voxels legend: a fixed low->high value scale (blue -> red), plus a
// live cube count. The colours mirror value_color() in voxel_store.py.
function renderVoxelsLegend(meta) {
  const box = document.getElementById("voxels-legend");
  const note = document.getElementById("voxels-note");
  if (!box) return;

  // Static value scale — only build it once.
  if (box.childElementCount === 0) {
    const stops = [
      { label: "low", color: [40, 90, 200] },
      { label: "", color: [40, 220, 180] },
      { label: "", color: [230, 210, 60] },
      { label: "high", color: [240, 70, 60] },
    ];
    stops.forEach((s) => {
      const item = document.createElement("span");
      item.className = "legend__item";
      const sw = document.createElement("span");
      sw.className = "legend__swatch";
      sw.style.background = rgb(s.color);
      const lb = document.createElement("span");
      lb.textContent = s.label;
      item.append(sw, lb);
      box.appendChild(item);
    });
  }

  if (note && meta && typeof meta.count === "number") {
    const cell = meta.cell_m >= 1 ? Math.round(meta.cell_m) : meta.cell_m;
    note.textContent = meta.count
      ? `${meta.count.toLocaleString()} voxels · ${cell} m cubes`
      : `no voxels · ${cell} m cubes`;
  }
}

/* ------------------------------ Camera rows ----------------------------- */
function renderCameraRows() {
  const list = document.getElementById("camera-list");
  const panel = document.getElementById("camera-panel");
  if (!list || !panel) return;

  panel.hidden = cameras.length === 0;
  list.innerHTML = "";

  cameras.forEach((cam) => {
    const row = document.createElement("div");
    row.className = "camrow";
    row.dataset.camId = cam.id;
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.title = "Focus the map on this camera";

    const dot = document.createElement("span");
    dot.className = "camrow__dot";
    dot.style.background = rgb(cam.color);

    const meta = document.createElement("span");
    meta.className = "camrow__meta";
    const name = document.createElement("span");
    name.className = "camrow__name";
    name.textContent = cam.name || `Camera ${cam.id}`;
    const sub = document.createElement("span");
    sub.className = "camrow__sub";
    sub.textContent = `${cam.position[1].toFixed(4)}, ${cam.position[0].toFixed(4)}`;
    meta.append(name, sub);

    const play = document.createElement("button");
    play.className = "camrow__play";
    play.type = "button";
    play.textContent = "▶";
    play.dataset.camId = cam.id;
    updatePlayButton(play, cam);

    row.append(dot, meta, play);

    const focus = () => focusCamera(cam.id);
    row.addEventListener("click", focus);
    row.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        focus();
      }
    });
    play.addEventListener("click", (e) => {
      e.stopPropagation(); // don't also fire the row's focus
      toggleVideoCard(cam);
    });

    list.appendChild(row);
  });
}

function markActiveRow(id) {
  document.querySelectorAll(".camrow").forEach((r) => {
    r.classList.toggle("is-active", String(r.dataset.camId) === String(id));
  });
}

function clipFor(cam) {
  return videoIndex?.mapping?.[String(cam.id)] || null;
}

function updatePlayButton(btn, cam) {
  const clip = clipFor(cam);
  if (!videoIndex) {
    btn.disabled = true;
    btn.title = `Open ${videoFolderName()} first`;
  } else if (!clip) {
    btn.disabled = true;
    btn.title = "No clip for this camera";
  } else {
    btn.disabled = false;
    btn.title = clip.by_order
      ? `Play ${clip.file} (matched by order — check it's the right camera)`
      : `Play ${clip.file}`;
  }
  btn.classList.toggle("is-on", videoCards.has(String(cam.id)));
}

function refreshPlayButtons() {
  document.querySelectorAll(".camrow__play").forEach((btn) => {
    const cam = cameras.find((c) => String(c.id) === String(btn.dataset.camId));
    if (cam) updatePlayButton(btn, cam);
  });
}

function videoFolderName() {
  return videoIndex?.folder || "video_source";
}

/* ---------------------------- Video previews ---------------------------- */
/* The clip is pinned to its camera on the map rather than parked in the
   sidebar, so you can see the feed and the frustum it belongs to at once. */

async function loadVideoIndex() {
  const status = document.getElementById("video-status");
  const btn = document.getElementById("load-videos-btn");
  if (status) status.textContent = "Reading folder…";
  if (btn) btn.disabled = true;

  try {
    const res = await fetch("/api/videos");
    if (!res.ok) throw new Error(`server said ${res.status}`);
    videoIndex = await res.json();

    const n = Object.keys(videoIndex.mapping || {}).length;
    if (!videoIndex.exists) {
      setVideoStatus(`No folder at ${videoIndex.path}. Create it and add clips.`, "warn");
    } else if (!videoIndex.files.length) {
      setVideoStatus(`${videoIndex.folder}/ is empty.`, "warn");
    } else if (!n) {
      setVideoStatus(
        `${videoIndex.files.length} clip(s) in ${videoIndex.folder}/, but none match a camera id. ` +
          `Name them like camera_<id>.mp4`,
        "warn"
      );
    } else {
      const guessed = Object.values(videoIndex.mapping).some((m) => m.by_order);
      setVideoStatus(
        `${n} of ${cameras.length} cameras matched in ${videoIndex.folder}/` +
          (guessed ? " (matched by order)" : ""),
        "ok"
      );
    }
    if (videoIndex.unplayable_types?.length) {
      console.warn(
        "These files may not play in a browser:",
        videoIndex.unplayable_types.join(", "),
        "— convert to .mp4 (H.264) or .webm"
      );
    }
  } catch (err) {
    setVideoStatus(`Couldn't read the folder: ${err.message}`, "warn");
  } finally {
    if (btn) btn.disabled = false;
    refreshPlayButtons();
  }
}

function setVideoStatus(text, kind) {
  const el = document.getElementById("video-status");
  if (!el) return;
  el.textContent = text;
  el.style.color = kind === "warn" ? "#f0a05a" : kind === "ok" ? "var(--ok)" : "var(--muted)";
}

function toggleVideoCard(cam) {
  const key = String(cam.id);
  if (videoCards.has(key)) {
    closeVideoCard(key);
  } else {
    openVideoCard(cam);
  }
  refreshPlayButtons();
}

function openVideoCard(cam) {
  const clip = clipFor(cam);
  if (!clip || !map) return;

  const card = document.createElement("div");
  card.className = "vidcard";
  card.style.setProperty("--cam", rgb(cam.color));

  const head = document.createElement("div");
  head.className = "vidcard__head";

  const dot = document.createElement("span");
  dot.className = "vidcard__dot";

  const name = document.createElement("span");
  name.className = "vidcard__name";
  name.textContent = cam.name || `Camera ${cam.id}`; // textContent: names come from user JSON

  const mkBtn = (label, act, title) => {
    const b = document.createElement("button");
    b.className = "vidcard__btn";
    b.type = "button";
    b.textContent = label;
    b.title = title;
    b.dataset.act = act;
    return b;
  };
  const collapseBtn = mkBtn("–", "collapse", "Collapse");
  const fullBtn = mkBtn("⛶", "full", "Fullscreen");
  const closeBtn = mkBtn("✕", "close", "Close");

  head.append(dot, name, collapseBtn, fullBtn, closeBtn);

  const body = document.createElement("div");
  body.className = "vidcard__body";
  const video = document.createElement("video");
  video.src = `/videos/${clip.file.split("/").map(encodeURIComponent).join("/")}`;
  video.controls = true;
  video.muted = true;      // required for autoplay to be allowed
  video.loop = true;
  video.playsInline = true;
  video.preload = "metadata";
  video.addEventListener("error", () => {
    body.classList.add("is-error");
    body.dataset.error = `Can't play ${clip.file} — try .mp4 (H.264) or .webm`;
  });
  body.appendChild(video);
  card.append(head, body);

  collapseBtn.addEventListener("click", () => {
    const collapsed = card.classList.toggle("is-collapsed");
    collapseBtn.textContent = collapsed ? "+" : "–";
    collapseBtn.title = collapsed ? "Expand" : "Collapse";
  });
  fullBtn.addEventListener("click", () => enterFullscreen(body, video));
  closeBtn.addEventListener("click", () => {
    closeVideoCard(String(cam.id));
    refreshPlayButtons();
  });
  // Clicking the card shouldn't feel like clicking the map behind it.
  card.addEventListener("mousedown", (e) => e.stopPropagation());

  const marker = new maplibregl.Marker({ element: card, anchor: "bottom", offset: [0, -14] })
    .setLngLat([cam.position[0], cam.position[1]])
    .addTo(map);

  videoCards.set(String(cam.id), { marker, card, video });
  video.play().catch(() => {
    /* autoplay refused — the controls are right there */
  });
  focusCamera(cam.id);
}

function closeVideoCard(key) {
  const entry = videoCards.get(key);
  if (!entry) return;
  entry.video.pause();
  entry.video.removeAttribute("src");
  entry.video.load(); // drop the buffer instead of leaving it downloading
  entry.marker.remove();
  videoCards.delete(key);
}

function closeAllVideoCards() {
  [...videoCards.keys()].forEach(closeVideoCard);
}

function enterFullscreen(body, video) {
  // Fullscreen the body, not the card: MapLibre keeps a transform on the marker
  // element to position it, which fights the fullscreen layout. iOS Safari only
  // ever allows the <video> itself, hence the fallback.
  if (body.requestFullscreen) {
    body.requestFullscreen().catch(() => video.webkitEnterFullscreen?.());
  } else if (video.webkitEnterFullscreen) {
    video.webkitEnterFullscreen();
  }
}

/* ------------------------------- Controls ------------------------------- */
function initControls() {
  // Layer toggles -> server (deck.gl layers over WebSocket).
  document.querySelectorAll("[data-layer]").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      socket.emit("toggle_layer", {
        name: checkbox.dataset.layer,
        visible: checkbox.checked,
      });
    });
  });

  // View toggles -> client-only MapLibre changes (no server round-trip).
  document.querySelectorAll("[data-view]").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      if (checkbox.dataset.view === "terrain") setTerrain(checkbox.checked);
      if (checkbox.dataset.view === "geoserver") setGeoserver(checkbox.checked);
    });
  });

  // Action toggles -> server actions (start/stop the live push).
  document.querySelectorAll("[data-action]").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      if (checkbox.dataset.action === "sphere") {
        socket.emit(checkbox.checked ? "start_sphere" : "stop_sphere");
      }
    });
  });

  const loadVideos = document.getElementById("load-videos-btn");
  if (loadVideos) loadVideos.addEventListener("click", loadVideoIndex);

  // "Fit scene" needs no server round-trip — the last snapshot already told us
  // where the scene is.
  const fit = document.getElementById("fit-scene-btn");
  if (fit) fit.addEventListener("click", () => flyToScene(sceneCenter, sceneView));

  initImportControls();
}

/* --------------------------- Import UI (new) ---------------------------- */
function initImportControls() {
  const sceneInput = document.getElementById("scene-json");
  const camsInput = document.getElementById("cameras-json");
  const loadBtn = document.getElementById("load-json-btn");
  const statusEl = document.getElementById("import-status");

  if (!sceneInput || !camsInput || !loadBtn) return;

  async function readFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        try {
          resolve(JSON.parse(reader.result));
        } catch (e) {
          reject(new Error(`Invalid JSON in ${file.name}: ${e.message}`));
        }
      };
      reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
      reader.readAsText(file);
    });
  }

  loadBtn.addEventListener("click", async () => {
    statusEl.textContent = "Reading files…";
    statusEl.style.color = "var(--muted)";

    try {
      let sceneData = null;
      if (sceneInput.files.length > 0) {
        sceneData = await readFile(sceneInput.files[0]);
      }

      let camerasData = [];
      for (const file of camsInput.files) {
        const j = await readFile(file);
        if (Array.isArray(j)) {
          camerasData.push(...j);
        } else if (j && typeof j === "object") {
          camerasData.push(j);
        }
      }

      if (camerasData.length === 0) {
        throw new Error("Please select at least one cameras JSON file (array or single object)");
      }

      statusEl.textContent = `Sending ${camerasData.length} camera(s)…`;
      socket.emit("load_json_scene", { scene: sceneData, cameras: camerasData });

      // clear inputs after send (optional)
      sceneInput.value = "";
      camsInput.value = "";
    } catch (err) {
      statusEl.textContent = "Error: " + err.message;
      statusEl.style.color = "#f66";
      setTimeout(() => { statusEl.textContent = ""; statusEl.style.color = "var(--muted)"; }, 4000);
    }
  });

  // live feedback when files chosen
  [sceneInput, camsInput].forEach((inp) => {
    inp.addEventListener("change", () => {
      const nScene = sceneInput.files.length;
      const nCams = camsInput.files.length;
      if (nScene || nCams) {
        statusEl.textContent = `Selected: ${nScene ? "scene + " : ""}${nCams} camera file(s)`;
        statusEl.style.color = "var(--muted)";
      }
    });
  });
}

/* ----------------------------- Status pill ------------------------------ */
function setStatus(kind, text) {
  const el = document.getElementById("status");
  el.classList.remove("ok", "off");
  if (kind) el.classList.add(kind);
  el.querySelector(".status-text").textContent = text;
}

/* ------------------------------- Sockets -------------------------------- */
function applySnapshot(snap) {
  appConfig = snap.config || {};
  cameras = snap.cameras || [];
  sceneCenter = snap.center || sceneCenter;
  sceneView = snap.view || sceneView;
  if (snap.voxels && typeof snap.voxels.cell_m === "number") voxelCellM = snap.voxels.cell_m;
  setBaseLayers(snap.layers);
  syncToggles(snap.state);
  syncSphereToggle(snap.sphere_running);
  renderOverlapLegend(snap.overlap);
  renderVoxelsLegend(snap.voxels);
  renderCameraRows();
}

function initSocket() {
  socket = io(); // same-origin

  socket.on("connect", () => setStatus("ok", "live"));
  socket.on("disconnect", () => setStatus("off", "disconnected"));
  socket.io.on("reconnect_attempt", () => setStatus(null, "reconnecting…"));

  // Full scene for a freshly connected client.
  socket.on("snapshot", (snap) => {
    if (!map) initMap(snap.view, snap.center || CENTER_FALLBACK);
    applySnapshot(snap);
  });

  // A toggle happened (here or on another client).
  socket.on("layers_updated", (msg) => {
    // "voxels" is push-driven: it lives in dynamicSpecs, not the base layers.
    // When its toggle goes off, drop the pushed copy so it stops drawing (the
    // base-layer list already omits it).
    if (msg.state && msg.state.voxels === false) dynamicSpecs.delete("voxels");
    setBaseLayers(msg.layers);
    syncToggles(msg.state);
  });

  // --- after JSON import: reload layers + fly to the new scene centre ---
  socket.on("scene_reloaded", (snap) => {
    // The old scene's clips point at cameras that no longer exist.
    closeAllVideoCards();
    videoIndex = null;
    setVideoStatus("", null);

    applySnapshot(snap);
    flyToScene(snap.center, snap.view);

    const st = document.getElementById("import-status");
    if (st) {
      st.textContent = `Scene loaded — ${cameras.length} camera(s), centred`;
      st.style.color = "var(--ok)";
      setTimeout(() => { st.textContent = ""; st.style.color = "var(--muted)"; }, 3000);
    }
  });

  socket.on("import_error", (msg) => {
    const st = document.getElementById("import-status");
    if (st) {
      st.textContent = "Import failed: " + (msg.error || "unknown");
      st.style.color = "#f66";
      setTimeout(() => { st.textContent = ""; st.style.color = "var(--muted)"; }, 4000);
    } else {
      console.error("Import error", msg);
    }
  });

  // --- server -> client push -------------------------------------------
  // A computed layer arrived from Python; upsert it and redraw.
  socket.on("dynamic_layer", (spec) => {
    dynamicSpecs.set(spec.id, spec);
    // Keep the voxels panel's live count in step with what just arrived.
    if (spec.id === "voxels") {
      renderVoxelsLegend({ count: (spec.data || []).length, cell_m: voxelCellM });
    }
    if (mapReady) redraw();
  });
  // A computed layer was retired.
  socket.on("remove_dynamic_layer", ({ id }) => {
    dynamicSpecs.delete(id);
    if (id === "voxels") renderVoxelsLegend({ count: 0, cell_m: voxelCellM });
    if (mapReady) redraw();
  });
  // The shared sphere demo started/stopped somewhere; sync the toggle.
  socket.on("sphere_state", (msg) => syncSphereToggle(msg.running));
}

/* -------------------------------- Boot ---------------------------------- */
window.addEventListener("DOMContentLoaded", () => {
  setStatus(null, "connecting…");
  initControls();
  initSocket();
});
