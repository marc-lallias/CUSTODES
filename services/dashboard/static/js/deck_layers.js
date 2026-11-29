/* ============================================================================
   deck_layers.js
   The single bridge between the server's framework-agnostic LayerSpec and a
   concrete deck.gl layer. Keeping the mapping here is what lets the Python
   side stay free of deck.gl's JS API: it sends { id, deck_type, data, props },
   and this file knows how to instantiate each type and wire its accessors.

   To support a new layer type, add it to both maps below (and a mesh, if it
   needs one) — nothing else changes.
   ========================================================================== */

// deck.gl's standalone bundle exposes everything under the global `deck`.
const LAYER_CONSTRUCTORS = {
  PathLayer: deck.PathLayer,
  ColumnLayer: deck.ColumnLayer,
  LineLayer: deck.LineLayer,
  ScatterplotLayer: deck.ScatterplotLayer,
  GeoJsonLayer: deck.GeoJsonLayer,         // GeoServer WFS features (GeoJSON)
  PolygonLayer: deck.PolygonLayer,         // for filled frustum far faces (translucent)
  SimpleMeshLayer: deck.SimpleMeshLayer,   // real 3D sphere (mesh-layers)
  IconLayer: deck.IconLayer,               // detection icons when zoomed out
  TextLayer: deck.TextLayer,               // voxel count next to those icons
};

// Per-type accessors that read fields from each data record. The field names
// here are the contract with the Python side (path, position, from/to, ...).
// Anything in spec.props is spread *after* these, so the server can override
// an accessor with a constant (e.g. a single getColor for all frustum edges).
const LAYER_ACCESSORS = {
  PathLayer: {
    getPath: (d) => d.path,
    getColor: (d) => d.color || [255, 255, 255],
  },
  ColumnLayer: {
    getPosition: (d) => d.position,
    getElevation: (d) => d.elevation || 0,
    getFillColor: (d) => d.color || [255, 255, 255],
  },
  LineLayer: {
    getSourcePosition: (d) => d.from,
    getTargetPosition: (d) => d.to,
    getColor: (d) => d.color || [255, 255, 255],
  },
  ScatterplotLayer: {
    getPosition: (d) => d.position,
    getFillColor: (d) => d.color || [255, 255, 255],
  },
  SimpleMeshLayer: {
    getPosition: (d) => d.position,
    getColor: (d) => d.color || [255, 255, 255],
    // Unit sphere scaled to d.radius metres on each axis.
    getScale: (d) => [d.radius || 5, d.radius || 5, d.radius || 5],
  },
  PolygonLayer: {
    getPolygon: (d) => d.polygon,
    getFillColor: (d) => d.color || [255, 255, 255],
    // Outline colour and extrusion height, used by the scene-area layers; a
    // record without them draws exactly as before (flat, outline = fill).
    getLineColor: (d) => d.line_color || d.color || [255, 255, 255],
    getElevation: (d) => d.elevation || 0,
  },
  GeoJsonLayer: {}, // data is a GeoJSON FeatureCollection; styling via props
  IconLayer: {
    getPosition: (d) => d.position,
    getColor: (d) => d.color || [255, 255, 255],
  },
  TextLayer: {
    getPosition: (d) => d.position,
    getText: (d) => String(d.text ?? ""),
    getColor: (d) => d.color || [255, 255, 255],
  },
};

/* ---- Meshes for SimpleMeshLayer (generated once) ------------------------
   deck.gl reads mesh coordinates as [east, north, up] in metres, so a shape
   built with +Z up arrives the right way up with the default orientation.
   ---------------------------------------------------------------------- */
function makeUnitSphere(segments = 18) {
  const positions = [];
  const normals = [];
  const indices = [];
  for (let i = 0; i <= segments; i++) {
    const theta = (i / segments) * Math.PI;        // 0..PI
    for (let j = 0; j <= segments; j++) {
      const phi = (j / segments) * 2 * Math.PI;     // 0..2PI
      const x = Math.sin(theta) * Math.cos(phi);
      const y = Math.sin(theta) * Math.sin(phi);
      const z = Math.cos(theta);
      positions.push(x, y, z);
      normals.push(x, y, z); // unit sphere: normal == position
    }
  }
  for (let i = 0; i < segments; i++) {
    for (let j = 0; j < segments; j++) {
      const a = i * (segments + 1) + j;
      const b = a + segments + 1;
      indices.push(a, b, a + 1, b, b + 1, a + 1);
    }
  }
  return {
    attributes: {
      POSITION: { value: new Float32Array(positions), size: 3 },
      NORMAL: { value: new Float32Array(normals), size: 3 },
    },
    indices: { value: new Uint16Array(indices), size: 1 },
  };
}
const SPHERE_MESH = makeUnitSphere();

/* A dome: the top half of a unit sphere, closed underneath with a disc so it
   doesn't look hollow when the map is pitched. Reads as a camera housing at
   ground level, unlike a floating dot. */
function makeUnitDome(rings = 12, segments = 28) {
  const positions = [];
  const normals = [];
  const indices = [];

  for (let i = 0; i <= rings; i++) {
    const theta = (i / rings) * (Math.PI / 2); // 0 = apex, PI/2 = rim
    const z = Math.cos(theta);
    const r = Math.sin(theta);
    for (let j = 0; j <= segments; j++) {
      const phi = (j / segments) * 2 * Math.PI;
      const x = r * Math.cos(phi);
      const y = r * Math.sin(phi);
      positions.push(x, y, z);
      normals.push(x, y, z); // unit sphere: normal == position
    }
  }
  for (let i = 0; i < rings; i++) {
    for (let j = 0; j < segments; j++) {
      const a = i * (segments + 1) + j;
      const b = a + segments + 1;
      indices.push(a, b, a + 1, b, b + 1, a + 1);
    }
  }

  // Base disc, facing down.
  const centre = positions.length / 3;
  positions.push(0, 0, 0);
  normals.push(0, 0, -1);
  for (let j = 0; j <= segments; j++) {
    const phi = (j / segments) * 2 * Math.PI;
    positions.push(Math.cos(phi), Math.sin(phi), 0);
    normals.push(0, 0, -1);
  }
  for (let j = 0; j < segments; j++) {
    indices.push(centre, centre + j + 2, centre + j + 1);
  }

  return {
    attributes: {
      POSITION: { value: new Float32Array(positions), size: 3 },
      NORMAL: { value: new Float32Array(normals), size: 3 },
    },
    indices: { value: new Uint16Array(indices), size: 1 },
  };
}
const DOME_MESH = makeUnitDome();

// The server names a mesh in spec.props.mesh; it never ships geometry.
const MESHES = { sphere: SPHERE_MESH, dome: DOME_MESH };

/** Build a single deck.gl layer from a server spec, or null if unknown. */
function buildDeckLayer(spec) {
  // Robustness: if the mesh-layers module isn't in the loaded bundle, draw the
  // sphere as a shaded point instead so the demo still works.
  if (spec.deck_type === "SimpleMeshLayer" && !deck.SimpleMeshLayer) {
    console.warn("SimpleMeshLayer unavailable; falling back to ScatterplotLayer");
    return new deck.ScatterplotLayer({
      id: spec.id,
      data: spec.data,
      getPosition: (d) => d.position,
      getFillColor: (d) => d.color || [255, 255, 255],
      radiusUnits: "meters",
      getRadius: (d) => d.radius || 5,
      radiusMinPixels: 3,
    });
  }

  const Ctor = LAYER_CONSTRUCTORS[spec.deck_type];
  if (!Ctor) {
    console.warn("Unknown deck layer type:", spec.deck_type);
    return null;
  }

  // SimpleMeshLayer needs the mesh injected (it isn't part of the data). The
  // server sends a *name* — pull it out of the props before they're spread, or
  // the string would clobber the geometry we just resolved.
  let props = spec.props || {};
  let extra = {};
  if (spec.deck_type === "SimpleMeshLayer") {
    const { mesh, ...rest } = props;
    extra = { mesh: MESHES[mesh] || SPHERE_MESH };
    props = rest;
  }

  return new Ctor({
    id: spec.id,
    data: spec.data,
    ...LAYER_ACCESSORS[spec.deck_type], // per-record accessors
    ...extra,                           // mesh, etc.
    ...props,                           // server props (may override above)
  });
}

/** Build all layers from a list of specs, dropping any that failed. */
function buildDeckLayers(specs) {
  return (specs || []).map(buildDeckLayer).filter(Boolean);
}
