/* ============================================================================
   dashboard.js
   Owns the browser side:
     - MapLibre base map + deck.gl overlay
     - terrain (hills/mountains), satellite ground and GeoServer WMS imagery
       (client-only toggles)
     - Socket.IO: layer toggles (client -> server) and live pushes (server ->
       client), kept in separate layer buckets so one never clobbers the other
     - the camera list: click to focus, play a clip pinned to the camera
     - the live-sphere demo controls

   Toggling never recreates the map, so the camera stays put across updates.
   ========================================================================== */

const CARTO_DARK = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";
const CENTER_FALLBACK = { longitude: -122.4194, latitude: 37.7749 };
const DEFAULT_SATELLITE_URL =
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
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

// Cameras + what you can watch of them.
let cameras = [];              // [{id, name, position:[lng,lat,alt], color, stream_url?}]
let sceneCenter = null;        // last known scene centre, for "Fit scene"
let sceneView = null;
let voxelCellM = 10;           // detection-grid cell size, for the live-count note
let overlapMaxCount = 4;       // overlap "N+" clamp, to recover count from value in tooltips
let videoIndex = null;         // /api/videos response, once asked for
let hubInfo = null;            // {connected, scenes:[...], selected, suspended}
let sceneInfo = null;          // {label, source} — what is on the map right now
// Opening every feed at once on a big scene would hammer the hub, so a scene
// you pick shows this many streams and the rest wait behind "Show streams".
const AUTO_STREAM_LIMIT = 6;
let pendingScenePick = null;   // scene id we asked for, until the map confirms
let promptedForScene = false;  // the picker auto-opens once, on an empty map
// camera id -> {cam, marker, card, body, nameEl, badge, media, kind, srcUrl}
const videoCards = new Map();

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
  map.on("zoom", onZoomForVoxelIcons);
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

/* Built deck.gl layers, keyed by layer id, remembered with the spec they came
   from. A detection push arrives several times a second and only ever changes
   one layer; rebuilding the frustums, the scene box and the camera domes each
   time meant re-uploading every attribute buffer at 5 Hz. Handing deck.gl back
   the *same* layer instance tells it nothing changed, so it does nothing. */
const layerCache = new Map();   // id -> {spec, layer}

function redraw() {
  if (!overlay) return;
  // Merge the two buckets, de-duplicating by layer id. A push-driven layer
  // (e.g. live "voxels") can arrive both in the connect snapshot's base layers
  // AND as a dynamic push; without this, deck.gl sees two layers with the same
  // id. Dynamic wins, since it's the freshest.
  const byId = new Map();
  for (const spec of baseSpecs) byId.set(spec.id, spec);
  for (const spec of dynamicSpecs.values()) byId.set(spec.id, spec);

  // Zoomed out with only a few detection voxels: draw icons instead of cubes.
  const voxels = byId.get("voxels");
  voxelIconsShown = !!voxels && voxelIconsWanted(voxels);
  if (voxelIconsShown) {
    byId.delete("voxels");
    for (const spec of voxelIconSpecs(voxels)) byId.set(spec.id, spec);
  }

  const layers = [];
  for (const [id, spec] of byId) {
    const cached = layerCache.get(id);
    // Identity, not deep equality: the server sends a fresh object whenever the
    // data actually changed, so the same object means the same picture.
    if (cached && cached.spec === spec) {
      layers.push(cached.layer);
      continue;
    }
    const layer = buildDeckLayer(spec);
    if (!layer) continue;
    layerCache.set(id, { spec, layer });
    layers.push(layer);
  }
  for (const id of [...layerCache.keys()]) {
    if (!byId.has(id)) layerCache.delete(id);   // layer switched off or gone
  }

  overlay.setProps({ layers });
}

/* ---------------------- Detection icons (zoomed out) --------------------
   A detection is a handful of 10 m cubes: at city zoom they are sub-pixel and
   simply vanish. Below a zoom level, and while there are few of them, the
   cubes are grouped (voxels closer than clusterM share a group) and each group
   is drawn as one fixed-size icon with its voxel count. Purely client-side:
   the server keeps sending the same cube layer, and zooming back in shows it.
   Settings: appConfig.voxelIcons (VOXEL_ICON_* in config.py); the sidebar
   toggle switches it for this viewer and is remembered in localStorage. */
const VOXEL_ICON_DEFAULTS = { maxZoom: 14, maxVoxels: 400, clusterM: 150 };
const VOXEL_ICON_STORE_KEY = "custodes.voxelIcons";
let voxelIconsOn = true;        // the sidebar toggle
let voxelIconsShown = false;    // what the last redraw actually drew
let voxelIconMemo = { src: null, specs: [] };

// A target reticle, white on transparent: deck.gl tints it (mask) per group.
const VOXEL_ICON = {
  url:
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">' +
        '<circle cx="32" cy="32" r="22" fill="none" stroke="#fff" stroke-width="6"/>' +
        '<circle cx="32" cy="32" r="8" fill="#fff"/>' +
        '<path d="M32 2v12M32 50v12M2 32h12M50 32h12" stroke="#fff" stroke-width="6" stroke-linecap="round"/>' +
        "</svg>"
    ),
  width: 64,
  height: 64,
  anchorY: 32,
  mask: true,
};

function voxelIconSettings() {
  return { ...VOXEL_ICON_DEFAULTS, ...(appConfig?.voxelIcons || {}) };
}

function voxelIconsWanted(spec) {
  if (!voxelIconsOn || !map) return false;
  const n = (spec.data || []).length;
  const s = voxelIconSettings();
  return n > 0 && n <= s.maxVoxels && map.getZoom() < s.maxZoom;
}

/** Group cube records ({position:[lng,lat,base], elevation, value, color}). */
function clusterVoxels(data, clusterM) {
  const lat0 = data[0].position[1];
  const mPerLng = 111320 * Math.cos((lat0 * Math.PI) / 180);
  const mPerLat = 110540;
  const groups = [];
  for (const d of data) {
    const [lng, lat, base] = d.position;
    const x = lng * mPerLng;
    const y = lat * mPerLat;
    const z = base + (d.elevation || 0) / 2;          // cube centre height
    let g = null;
    for (const c of groups) {
      if (Math.hypot(c.x - x, c.y - y, c.z - z) <= clusterM) { g = c; break; }
    }
    if (!g) {
      g = { x, y, z, sx: 0, sy: 0, sz: 0, n: 0, best: d };
      groups.push(g);
    }
    g.sx += x; g.sy += y; g.sz += z; g.n += 1;
    g.x = g.sx / g.n; g.y = g.sy / g.n; g.z = g.sz / g.n;  // running centroid
    if ((d.value ?? 0) > (g.best.value ?? 0)) g.best = d;
  }
  return groups.map((g) => ({
    position: [g.x / mPerLng, g.y / mPerLat, g.z],
    count: g.n,
    value: g.best.value ?? 0,
    color: [...(g.best.color || [240, 70, 60]).slice(0, 3), 255],
  }));
}

/** The icon + count layers for one cube spec; memoised so an unchanged push
    hands deck.gl the same spec objects (and so the same layer instances). */
function voxelIconSpecs(spec) {
  if (voxelIconMemo.src === spec) return voxelIconMemo.specs;
  const groups = clusterVoxels(spec.data, voxelIconSettings().clusterM);
  const specs = [
    {
      id: "voxels-icons",
      deck_type: "IconLayer",
      data: groups,
      props: {
        getIcon: () => VOXEL_ICON,
        getSize: 34,
        sizeUnits: "pixels",
        billboard: true,
        pickable: true,
      },
    },
    {
      id: "voxels-icons-count",
      deck_type: "TextLayer",
      data: groups.filter((g) => g.count > 1).map((g) => ({
        position: g.position, text: g.count, color: [255, 255, 255],
      })),
      props: {
        getSize: 13,
        sizeUnits: "pixels",
        getPixelOffset: [20, -20],
        getTextAnchor: "start",
        fontWeight: 700,
        outlineWidth: 3,
        outlineColor: [0, 0, 0, 255],
        fontSettings: { sdf: true },
        billboard: true,
      },
    },
  ];
  voxelIconMemo = { src: spec, specs };
  return specs;
}

function setVoxelIcons(on) {
  voxelIconsOn = !!on;
  try { localStorage.setItem(VOXEL_ICON_STORE_KEY, voxelIconsOn ? "1" : "0"); } catch (_) {}
  if (mapReady) redraw();
}

function loadVoxelIconsPref() {
  try {
    const v = localStorage.getItem(VOXEL_ICON_STORE_KEY);
    if (v !== null) voxelIconsOn = v === "1";
  } catch (_) {}
  const box = document.querySelector('[data-view="voxel-icons"]');
  if (box) box.checked = voxelIconsOn;
}

// Redraw only when zooming crosses the threshold, not on every zoom frame.
function onZoomForVoxelIcons() {
  const voxels = dynamicSpecs.get("voxels") || baseSpecs.find((s) => s.id === "voxels");
  if (!voxels) return;
  if (voxelIconsWanted(voxels) !== voxelIconsShown) {
    redraw();
    renderVoxelsLegend({ count: (voxels.data || []).length, cell_m: voxelCellM });
  }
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
  if (layer.id === "voxels-icons") {
    const n = object.count || 1;
    return {
      text: `detection: ${n} voxel${n === 1 ? "" : "s"}, max value ${(object.value ?? 0).toFixed(2)}` +
        ` · ${Math.round(object.position[2])} m\nclick to zoom in`,
    };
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
  if (layer.id === "voxels-icons") {
    // Zoom just past the threshold, where the cubes come back.
    map.flyTo({
      center: [object.position[0], object.position[1]],
      zoom: Math.max(map.getZoom(), voxelIconSettings().maxZoom + 1),
      essential: true,
    });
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

/** Did the scene centre actually move? Unknown before/after counts as moved. */
function sceneMoved(before, after) {
  if (!before || !after) return true;
  return (
    Math.abs(before.longitude - after.longitude) > 1e-6 ||
    Math.abs(before.latitude - after.latitude) > 1e-6
  );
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

/* ------------------------- Satellite ground ----------------------------- */
/* Aerial imagery drawn over the dark base map's ground but under its labels
   and roads-as-symbols, the hillshade and the GeoServer overlay, so relief
   shading and place names stay readable. Drapes onto the terrain when on. */
function setSatellite(on) {
  const SRC = "satellite";
  const LYR = "satellite-layer";
  const cfg = appConfig?.satellite || {};

  if (on) {
    if (!map.getSource(SRC)) {
      map.addSource(SRC, {
        type: "raster",
        tiles: [cfg.tileUrl || DEFAULT_SATELLITE_URL],
        tileSize: 256,
        maxzoom: 19,
        attribution: cfg.attribution || "Imagery © Esri",
      });
    }
    if (!map.getLayer(LYR)) {
      map.addLayer({ id: LYR, type: "raster", source: SRC }, satelliteBeforeId());
    }
  } else if (map.getLayer(LYR)) {
    map.removeLayer(LYR); // source kept for instant re-enable
  }
}

// The first layer the imagery must stay under: the hillshade, the GeoServer
// overlay, or the style's first label layer, whichever comes first.
function satelliteBeforeId() {
  for (const layer of map.getStyle().layers) {
    if (layer.id === "hillshade" || layer.id === "geoserver-wms-layer" || layer.type === "symbol") {
      return layer.id;
    }
  }
  return undefined;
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
  const satellite = document.querySelector('[data-view="satellite"]');
  if (satellite) setSatellite(satellite.checked);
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
    // The analysis only runs when the layer is switched on, so until then
    // there is a colour key but no count — say so rather than showing a zero.
    const cells = meta.cells ?? meta.voxels;
    note.textContent =
      meta.computed === false || cells === undefined || cells === null
        ? `cameras per ${cell} m cell${floor} · switch on to measure`
        : `cameras per ${cell} m cell · ${cells.toLocaleString()} cells${floor}`;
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
      ? `${meta.count.toLocaleString()} voxels · ${cell} m cubes` +
        (voxelIconsShown ? " · shown as icons, zoom in for cubes" : "")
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
    // Hub cameras know whether they're actually streaming; say so next to the
    // position, so a dead feed is visible before you click play.
    sub.textContent =
      `${cam.position[1].toFixed(4)}, ${cam.position[0].toFixed(4)}` +
      (cam.stream_state ? ` · ${cam.stream_state}` : "");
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

/* ------------------------------ Scene panel ----------------------------- */
/* "What am I looking at, and what else could I look at?" — the current scene,
   and the hub's list of scenes one click away. */

function sceneSummary(sceneId) {
  return (hubInfo?.scenes || []).find((sc) => sc.scene_id === sceneId) || null;
}

function formatSize(metres) {
  if (!metres) return "";
  return metres >= 1000 ? `${(metres / 1000).toFixed(1)} km box` : `${Math.round(metres)} m box`;
}

function renderScenePanel() {
  const nameEl = document.getElementById("scene-current-name");
  const subEl = document.getElementById("scene-current-sub");
  const dotEl = document.getElementById("scene-current-dot");
  if (!nameEl || !subEl) return;

  const chosen = sceneSummary(hubInfo?.selected);
  nameEl.textContent = sceneInfo?.label || "No scene loaded";

  const bits = [];
  if (cameras.length) bits.push(`${cameras.length} camera${cameras.length === 1 ? "" : "s"}`);
  const liveCount = cameras.filter((c) => liveFor(c)).length;
  if (liveCount) bits.push(`${liveCount} streaming`);
  if (chosen?.size_m) bits.push(formatSize(chosen.size_m));
  if (sceneInfo?.source === "files") bits.push("from files");
  subEl.textContent = bits.join(" · ") || "press Import scene";

  if (dotEl) dotEl.style.background = chosen ? rgb(chosen.color) : "var(--muted)";

  const count = document.getElementById("camera-count");
  if (count) count.textContent = cameras.length ? String(cameras.length) : "";

  renderSceneList();
  refreshStreamsButton();
}

function renderSceneList() {
  const list = document.getElementById("scene-list");
  const status = document.getElementById("scene-picker-status");
  if (!list || !status) return;

  list.innerHTML = "";

  if (!hubInfo) {
    status.textContent = "The camera hub is switched off (HUB_ENABLED=0).";
    return;
  }
  if (!hubInfo.connected) {
    status.textContent = hubInfo.last_error
      ? `No hub at ${hubInfo.url} — ${hubInfo.last_error}. Retrying…`
      : `Connecting to the hub at ${hubInfo.url}…`;
    return;
  }
  if (!hubInfo.scenes.length) {
    status.textContent = hubInfo.updated_at
      ? "The hub is connected but has no scene yet."
      : "Asking the hub what it has…";
    return;
  }

  status.textContent = hubInfo.suspended
    ? "A scene from files is on the map — pick one to hand the map back to the hub."
    : "Pick a scene to put it on the map.";

  const rows = [...hubInfo.scenes];
  hubInfo.scenes.forEach((sc) => list.appendChild(sceneRow(sc)));
  // Only worth offering when there is more than one thing to combine.
  if (rows.length > 1) list.appendChild(allScenesRow(rows));
}

function sceneRow(sc) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "scenerow";
  row.dataset.sceneId = sc.scene_id;
  const isOn = !hubInfo.suspended && hubInfo.selected === sc.scene_id;
  row.classList.toggle("is-active", isOn);
  row.title = `Load ${sc.name} — origin ${sc.origin.lat.toFixed(4)}, ${sc.origin.lon.toFixed(4)}`;

  const dot = document.createElement("span");
  dot.className = "scenerow__dot";
  dot.style.background = rgb(sc.color);

  const meta = document.createElement("span");
  meta.className = "scenerow__meta";
  const name = document.createElement("span");
  name.className = "scenerow__name";
  name.textContent = sc.name;                 // textContent: names come from the hub
  const sub = document.createElement("span");
  sub.className = "scenerow__sub";
  const cams = `${sc.cameras} camera${sc.cameras === 1 ? "" : "s"}`;
  sub.textContent = [cams, sc.live ? `${sc.live} live` : null, formatSize(sc.size_m)]
    .filter(Boolean)
    .join(" · ");
  meta.append(name, sub);

  const mark = document.createElement("span");
  mark.className = "scenerow__mark";
  mark.textContent = isOn ? "on map" : "load";

  row.append(dot, meta, mark);
  row.addEventListener("click", () => pickScene(sc.scene_id));
  return row;
}

function allScenesRow(rows) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "scenerow scenerow--all";
  const isOn = !hubInfo.suspended && !hubInfo.selected;
  row.classList.toggle("is-active", isOn);

  const meta = document.createElement("span");
  meta.className = "scenerow__meta";
  const name = document.createElement("span");
  name.className = "scenerow__name";
  name.textContent = "All scenes";
  const sub = document.createElement("span");
  sub.className = "scenerow__sub";
  const cams = rows.reduce((n, sc) => n + sc.cameras, 0);
  sub.textContent = `${rows.length} scenes · ${cams} cameras`;
  meta.append(name, sub);

  const mark = document.createElement("span");
  mark.className = "scenerow__mark";
  mark.textContent = isOn ? "on map" : "load";

  row.append(meta, mark);
  row.addEventListener("click", () => pickScene(null));
  return row;
}

function pickScene(sceneId) {
  // The server owns the choice: it rebuilds the scene and broadcasts it, so
  // every open dashboard follows along. We just say what was clicked.
  pendingScenePick = sceneId ?? "__all__";
  setSceneStatus("Loading…");
  socket.emit("select_hub_scene", { scene_id: sceneId });
}

function setSceneStatus(text) {
  const status = document.getElementById("scene-picker-status");
  if (status) status.textContent = text;
}

function toggleScenePicker(force) {
  const picker = document.getElementById("scene-picker");
  const btn = document.getElementById("import-scene-btn");
  if (!picker || !btn) return;
  const open = force !== undefined ? force : picker.hidden;
  picker.hidden = !open;
  btn.setAttribute("aria-expanded", String(open));
  btn.classList.toggle("is-on", open);
  if (open) renderSceneList();
}

/* ------------------------------ Streams --------------------------------- */
/* Picking a scene should *show* you the scene: its area, its cameras and what
   they see. Opening every feed at once would be a wall of video, so the first
   few open themselves and the button opens the rest. */

function streamableCameras() {
  return cameras.filter((c) => liveFor(c));
}

function openStreams(limit) {
  const wanted = streamableCameras();
  const opened = wanted.filter((c) => videoCards.has(String(c.id))).length;
  let budget = limit === undefined ? wanted.length : Math.max(limit - opened, 0);
  wanted.forEach((cam) => {
    if (budget <= 0 || videoCards.has(String(cam.id))) return;
    openVideoCard(cam);
    budget -= 1;
  });
  refreshPlayButtons();
  refreshStreamsButton();
}

function closeStreams() {
  closeAllVideoCards();
  refreshPlayButtons();
  refreshStreamsButton();
}

function refreshStreamsButton() {
  const btn = document.getElementById("streams-btn");
  if (!btn) return;
  const streamable = streamableCameras().length;
  const open = videoCards.size;
  btn.disabled = streamable === 0 && open === 0;
  btn.textContent = open ? `Hide streams (${open})` : "Show streams";
  btn.title = streamable
    ? open
      ? "Close every video card on the map"
      : `Pin ${streamable} live feed${streamable === 1 ? "" : "s"} to the map`
    : "No camera in this scene is streaming";
  btn.classList.toggle("is-on", open > 0);
}

function markActiveRow(id) {
  document.querySelectorAll(".camrow").forEach((r) => {
    r.classList.toggle("is-active", String(r.dataset.camId) === String(id));
  });
}

function clipFor(cam) {
  return videoIndex?.mapping?.[String(cam.id)] || null;
}

/* The camera's live feed: an MJPEG stream the server proxies from the hub, so
   it's a same-origin URL and an <img> can just point at it. Cameras that don't
   come from the hub have none, and fall back to a recorded clip. */
function liveFor(cam) {
  return cam.stream_url || null;
}

/* Where a matched clip is served from (/videos/<name>, path-escaped). */
function clipUrl(clip) {
  return clip ? `/videos/${clip.file.split("/").map(encodeURIComponent).join("/")}` : null;
}

function updatePlayButton(btn, cam) {
  const live = liveFor(cam);
  const clip = clipFor(cam);
  const state = cam.stream_state ? ` (${cam.stream_state})` : "";
  if (live) {
    btn.disabled = false;
    btn.title = `Watch ${cam.name || cam.id} live${state}` + (clip ? ` — or its clip ${clip.file}` : "");
  } else if (clip) {
    btn.disabled = false;
    btn.title = clip.by_order
      ? `Play ${clip.file} (matched by order — check it's the right camera)`
      : `Play ${clip.file}`;
  } else if (!videoIndex) {
    btn.disabled = true;
    btn.title = `No live stream — press "Clips" to look for a recording`;
  } else {
    btn.disabled = true;
    btn.title = "No live stream or clip for this camera";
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
      setVideoStatus(`No clip folder at ${videoIndex.path}.`, "warn");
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
    refreshStreamsButton();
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
  refreshStreamsButton();
}

function openVideoCard(cam) {
  const live = liveFor(cam);
  const clip = clipFor(cam);
  if ((!live && !clip) || !map) return;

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

  const badge = document.createElement("span");
  badge.className = "vidcard__badge";

  const mkBtn = (label, act, title) => {
    const b = document.createElement("button");
    b.className = "vidcard__btn";
    b.type = "button";
    b.textContent = label;
    b.title = title;
    b.dataset.act = act;
    return b;
  };
  // Only offer the switch when there is something to switch to.
  const swapBtn = live && clip ? mkBtn("⇄", "swap", "Switch between live and clip") : null;
  const collapseBtn = mkBtn("–", "collapse", "Collapse");
  const fullBtn = mkBtn("⛶", "full", "Fullscreen");
  const closeBtn = mkBtn("✕", "close", "Close");

  head.append(dot, name, badge);
  if (swapBtn) head.appendChild(swapBtn);
  head.append(collapseBtn, fullBtn, closeBtn);

  const body = document.createElement("div");
  body.className = "vidcard__body";
  card.append(head, body);

  const entry = { cam, card, body, badge, media: null, kind: null, srcUrl: null };

  if (swapBtn) {
    swapBtn.addEventListener("click", () => setCardSource(entry, entry.kind === "live" ? "clip" : "live"));
  }
  collapseBtn.addEventListener("click", () => {
    const collapsed = card.classList.toggle("is-collapsed");
    collapseBtn.textContent = collapsed ? "+" : "–";
    collapseBtn.title = collapsed ? "Expand" : "Collapse";
  });
  fullBtn.addEventListener("click", () => enterFullscreen(body, entry.media));
  closeBtn.addEventListener("click", () => {
    closeVideoCard(String(cam.id));
    refreshPlayButtons();
    refreshStreamsButton();
  });
  // Clicking the card shouldn't feel like clicking the map behind it.
  card.addEventListener("mousedown", (e) => e.stopPropagation());

  entry.marker = new maplibregl.Marker({ element: card, anchor: "bottom", offset: [0, -14] })
    .setLngLat([cam.position[0], cam.position[1]])
    .addTo(map);

  videoCards.set(String(cam.id), entry);
  // Live by default: a camera that is streaming right now is what you asked
  // for; the recorded clip is the fallback.
  setCardSource(entry, live ? "live" : "clip");
  focusCamera(cam.id);
}

/* Point one card at either the live stream or the recorded clip. Rebuilds the
   media element, because MJPEG needs an <img> and a clip needs a <video>. */
function setCardSource(entry, kind) {
  const cam = entry.cam;
  const live = liveFor(cam);
  const clip = clipFor(cam);
  if (kind === "live" && !live) kind = "clip";
  if (kind === "clip" && !clip) kind = live ? "live" : null;
  if (!kind) {
    closeVideoCard(String(cam.id));
    return;
  }

  stopMedia(entry);
  entry.body.classList.remove("is-error");
  delete entry.body.dataset.error;
  entry.kind = kind;

  if (kind === "live") {
    const img = document.createElement("img");
    img.alt = "";                       // decorative: the head already names it
    // Cache-buster: reopening a card must start a fresh stream rather than
    // resume a connection the browser thinks it already has.
    entry.srcUrl = live;
    img.src = `${live}${live.includes("?") ? "&" : "?"}t=${Date.now()}`;
    img.addEventListener("error", () => {
      entry.body.classList.add("is-error");
      entry.body.dataset.error = cam.stream_state
        ? `No picture — the hub says this camera is ${cam.stream_state}`
        : "No picture — the hub isn't streaming this camera";
    });
    entry.media = img;
    entry.body.appendChild(img);
  } else {
    const video = document.createElement("video");
    entry.srcUrl = clipUrl(clip);
    video.src = entry.srcUrl;
    video.controls = true;
    video.muted = true;      // required for autoplay to be allowed
    video.loop = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.addEventListener("error", () => {
      entry.body.classList.add("is-error");
      entry.body.dataset.error = `Can't play ${clip.file} — try .mp4 (H.264) or .webm`;
    });
    entry.media = video;
    entry.body.appendChild(video);
    video.play().catch(() => {
      /* autoplay refused — the controls are right there */
    });
  }
  updateCardBadge(entry);
}

/* The badge says which of the two you're looking at, and for a live feed what
   the hub thinks of it ("live", "reconnecting", "paused"). */
function updateCardBadge(entry) {
  const live = entry.kind === "live";
  entry.badge.textContent = live ? entry.cam.stream_state || "live" : "clip";
  entry.badge.classList.toggle("is-live", live && (entry.cam.stream_state || "live") === "live");
  entry.badge.title = live
    ? "Live from the camera hub"
    : `Recorded clip: ${clipFor(entry.cam)?.file || ""}`;
}

/* Detach whatever is playing. An MJPEG <img> downloads forever until its src
   goes away, so this is what actually hangs up on the hub. */
function stopMedia(entry) {
  const el = entry.media;
  if (!el) return;
  if (el.tagName === "VIDEO") {
    el.pause();
    el.removeAttribute("src");
    el.load(); // drop the buffer instead of leaving it downloading
  } else {
    el.removeAttribute("src");
  }
  el.remove();
  entry.media = null;
  entry.srcUrl = null;
}

function closeVideoCard(key) {
  const entry = videoCards.get(key);
  if (!entry) return;
  stopMedia(entry);
  entry.marker.remove();
  videoCards.delete(key);
}

function closeAllVideoCards() {
  [...videoCards.keys()].forEach(closeVideoCard);
}

/* A new scene arrived (hub change or JSON import). Keep the cards whose camera
   is still there — closing a live feed because the hub reported an unrelated
   change would be maddening — and drop only the ones that vanished. */
function reconcileVideoCards() {
  [...videoCards.entries()].forEach(([key, entry]) => {
    const cam = cameras.find((c) => String(c.id) === key);
    if (!cam) {
      closeVideoCard(key);
      return;
    }
    entry.cam = cam;
    entry.marker.setLngLat([cam.position[0], cam.position[1]]);
    entry.card.style.setProperty("--cam", rgb(cam.color));
    entry.card.querySelector(".vidcard__name").textContent = cam.name || `Camera ${cam.id}`;
    // Only re-point the media if its URL actually changed: rebuilding it would
    // restart the stream on every hub event.
    const wanted = entry.kind === "live" ? liveFor(cam) : clipUrl(clipFor(cam));
    if (wanted !== entry.srcUrl) {
      setCardSource(entry, entry.kind);
    } else {
      updateCardBadge(entry);
    }
  });
}

function enterFullscreen(body, media) {
  // Fullscreen the body, not the card: MapLibre keeps a transform on the marker
  // element to position it, which fights the fullscreen layout. iOS Safari only
  // ever allows the <video> itself, hence the fallback.
  if (body.requestFullscreen) {
    body.requestFullscreen().catch(() => media?.webkitEnterFullscreen?.());
  } else if (media?.webkitEnterFullscreen) {
    media.webkitEnterFullscreen();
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
      if (checkbox.dataset.view === "satellite") setSatellite(checkbox.checked);
      if (checkbox.dataset.view === "voxel-icons") setVoxelIcons(checkbox.checked);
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

  // "Import scene" opens the hub's list; a row in it loads that scene.
  const importScene = document.getElementById("import-scene-btn");
  if (importScene) importScene.addEventListener("click", () => toggleScenePicker());

  // One button for every feed at once: show them all, or clear the map.
  const streams = document.getElementById("streams-btn");
  if (streams) {
    streams.addEventListener("click", () => (videoCards.size ? closeStreams() : openStreams()));
  }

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
  if (snap.hub !== undefined) hubInfo = snap.hub;
  if (snap.scene_info) sceneInfo = snap.scene_info;
  sceneCenter = snap.center || sceneCenter;
  sceneView = snap.view || sceneView;
  if (snap.voxels && typeof snap.voxels.cell_m === "number") voxelCellM = snap.voxels.cell_m;
  setBaseLayers(snap.layers);
  syncToggles(snap.state);
  syncSphereToggle(snap.sphere_running);
  renderOverlapLegend(snap.overlap);
  renderVoxelsLegend(snap.voxels);
  renderCameraRows();
  renderScenePanel();
  maybePromptScenePick();
}

/* Landing on the demo scene with a hub full of real ones is a dead end for a
   newcomer: open the picker for them, once, so the next step is visible. */
function maybePromptScenePick() {
  if (promptedForScene) return;
  if (sceneInfo?.source !== "demo" || !hubInfo?.scenes?.length) return;
  promptedForScene = true;
  toggleScenePicker(true);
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
    // Switching the overlap on is what computes it, so this is when its cube
    // count becomes real.
    if (msg.overlap) renderOverlapLegend(msg.overlap);
  });

  // --- after JSON import: reload layers + fly to the new scene centre ---
  socket.on("scene_reloaded", (snap) => {
    const hadVideoIndex = videoIndex !== null;
    const previousCenter = sceneCenter;
    const picked = pendingScenePick !== null && snap.source === "scene-picked";
    pendingScenePick = null;
    applySnapshot(snap);
    // Keep the open cards whose camera survived the reload (the hub reloads the
    // scene on every change it sees, and that must not kill a live feed); the
    // rest are cards for cameras that no longer exist.
    reconcileVideoCards();
    refreshPlayButtons();
    refreshStreamsButton();
    // The clip mapping is keyed by camera id, so it has to be re-read when the
    // cameras change — but only if it was ever asked for.
    if (hadVideoIndex) loadVideoIndex();
    // The server says whether a person asked for this scene (fly there) or the
    // hub merely refreshed the one already on screen (leave the map alone).
    const recenter = snap.recenter ?? sceneMoved(previousCenter, snap.center);
    if (recenter) flyToScene(snap.center, snap.view);

    if (picked) {
      // You asked to see this scene: show it. Its area is already drawn; put
      // the first few camera feeds on the map too, and close the picker.
      closeStreams();
      openStreams(AUTO_STREAM_LIMIT);
      toggleScenePicker(false);
      const extra = streamableCameras().length - videoCards.size;
      setSceneStatus(
        extra > 0
          ? `${videoCards.size} of ${streamableCameras().length} feeds shown — "Show streams" for the rest`
          : "Pick a scene to put it on the map."
      );
    }
    if (snap.source === "files") toggleScenePicker(false);

    const st = document.getElementById("import-status");
    if (st && snap.source === "files") {
      st.textContent = `Loaded — ${cameras.length} camera(s)`;
      st.style.color = "var(--ok)";
      setTimeout(() => { st.textContent = ""; st.style.color = "var(--muted)"; }, 3000);
    }
  });

  // The hub's scene list changed while we were looking at something else
  // (a file-loaded scene). Refresh the picker only; the map is not ours.
  socket.on("hub_scenes", (info) => {
    hubInfo = info;
    renderScenePanel();
  });

  socket.on("import_error", (msg) => {
    if (pendingScenePick !== null) {
      pendingScenePick = null;
      setSceneStatus(`Couldn't load that scene: ${msg.error || "unknown error"}`);
    }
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
  loadVoxelIconsPref();
  initControls();
  initSocket();
});
