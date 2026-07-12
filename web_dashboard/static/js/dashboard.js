/* ============================================================================
   dashboard.js
   Owns the browser side:
     - MapLibre base map + deck.gl overlay
     - terrain (hills/mountains) and GeoServer WMS imagery (client-only toggles)
     - Socket.IO: layer toggles (client -> server) and live pushes (server ->
       client), kept in separate layer buckets so one never clobbers the other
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
//   baseSpecs    – the toggle layers (frustums/voxels/rays/cameras)
//   dynamicSpecs – layers pushed from Python (the live sphere), keyed by id
let baseSpecs = [];
const dynamicSpecs = new Map();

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
  overlay = new deck.MapboxOverlay({ layers: [] });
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
  const specs = [...baseSpecs, ...dynamicSpecs.values()];
  overlay.setProps({ layers: buildDeckLayers(specs) });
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

  // --- NEW: JSON import controls (scene.json + cameras.json or per-cam) ---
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
function initSocket() {
  socket = io(); // same-origin

  socket.on("connect", () => setStatus("ok", "live"));
  socket.on("disconnect", () => setStatus("off", "disconnected"));
  socket.io.on("reconnect_attempt", () => setStatus(null, "reconnecting…"));

  // Full scene for a freshly connected client.
  socket.on("snapshot", (snap) => {
    appConfig = snap.config || {};
    if (!map) initMap(snap.view, snap.center || CENTER_FALLBACK);
    setBaseLayers(snap.layers);
    syncToggles(snap.state);
    syncSphereToggle(snap.sphere_running);
    // Camera list is already here for the future video panel:
    // renderCameraPreviews(snap.cameras);
  });

  // A toggle happened (here or on another client).
  socket.on("layers_updated", (msg) => {
    setBaseLayers(msg.layers);
    syncToggles(msg.state);
  });

  // --- after JSON import: reload layers + auto-fly to new scene center ---
  socket.on("scene_reloaded", (snap) => {
    appConfig = snap.config || {};
    setBaseLayers(snap.layers);
    syncToggles(snap.state);
    syncSphereToggle(snap.sphere_running);

    // Auto-center / fly to the loaded scene (user request)
    if (map && snap.center) {
      setTimeout(() => {
        map.flyTo({
          center: [snap.center.longitude, snap.center.latitude],
          zoom: 15.5,
          pitch: 55,
          bearing: 20,
          duration: 1500
        });
      }, 150);
    }

    const st = document.getElementById("import-status");
    if (st) {
      st.textContent = "Scene loaded ✓  (centered)";
      st.style.color = "var(--ok)";
      setTimeout(() => { st.textContent = ""; st.style.color = "var(--muted)"; }, 2500);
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
    if (mapReady) redraw();
  });
  // A computed layer was retired.
  socket.on("remove_dynamic_layer", ({ id }) => {
    dynamicSpecs.delete(id);
    if (mapReady) redraw();
  });
  // The shared sphere demo started/stopped somewhere; sync the toggle.
  socket.on("sphere_state", (msg) => syncSphereToggle(msg.running));
}

/* ===========================================================================
   FUTURE: per-camera video preview.
   The data is already delivered (snapshot.cameras: [{id, name, position}]).
   A first implementation needs no backend change beyond serving the files:

     function renderCameraPreviews(cameras) {
       const list = document.getElementById("camera-list");
       list.innerHTML = "";
       const folder = document.getElementById("video-folder").value || "";
       cameras.forEach((cam) => {
         const v = document.createElement("video");
         v.src = `/videos/${folder}/${cam.id}.mp4`; // see app.py /videos route
         v.controls = true;
         v.muted = true;
         list.appendChild(v);
       });
       document.getElementById("camera-previews").hidden = false;
     }
   =========================================================================== */

/* -------------------------------- Boot ---------------------------------- */
window.addEventListener("DOMContentLoaded", () => {
  setStatus(null, "connecting…");
  initControls();
  initSocket();
});
