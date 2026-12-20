"""Runtime configuration, read from environment variables.

Everything here has a sensible default so the app runs with zero setup,
but each value can be overridden (see the root compose.yaml, service "dashboard").
"""

import os


class Config:
    # Network
    HOST = os.environ.get("DASHBOARD_HOST", "0.0.0.0")
    PORT = int(os.environ.get("DASHBOARD_PORT", "5000"))

    # Flask session signing. Override in production.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    # --- GeoServer (WMS imagery overlay) ------------------------------
    # Rendered by MapLibre as a raster overlay (browser-side). Point these at
    # your own GeoServer. The default is a well-known public demo GeoServer so
    # the toggle does something out of the box; "topp:states" covers the US,
    # which happens to include the demo scene (San Francisco) — zoom out to see
    # the state polygons. Swap in your workspace:layer.
    GEOSERVER_WMS_URL = os.environ.get("GEOSERVER_WMS_URL", "https://ahocevar.com/geoserver/wms")
    GEOSERVER_WMS_LAYERS = os.environ.get("GEOSERVER_WMS_LAYERS", "topp:states")

    # --- Terrain (hills and mountains) --------------------------------
    # A terrarium-encoded DEM tileset. The default is AWS's public open
    # elevation tiles (no key). If you publish your own DEM as terrain-RGB in
    # GeoServer, put its tile URL template here instead.
    TERRAIN_DEM_URL = os.environ.get(
        "TERRAIN_DEM_URL",
        "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
    )

    # --- Satellite imagery (ground in "satellite" mode) ----------------
    # An XYZ raster tile URL template ({z}/{y}/{x} or {z}/{x}/{y}, as the provider
    # wants). The default is Esri World Imagery: public, no key, attribution
    # required (shown on the map). Swap in your own provider/GeoServer here.
    SATELLITE_TILE_URL = os.environ.get(
        "SATELLITE_TILE_URL",
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    )
    SATELLITE_ATTRIBUTION = os.environ.get(
        "SATELLITE_ATTRIBUTION",
        "Imagery © Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    )

    # --- Real-time push demo (server -> client sphere) ----------------
    SPHERE_HZ = float(os.environ.get("SPHERE_HZ", "10"))  # frames per second

    # --- Voxels & frustum overlap -------------------------------------
    # Cube edge length in metres. The scene's box is filled with cubes this big;
    # the same size is used for the detection voxels and the overlap cubes.
    VOXEL_CELL_M = float(os.environ.get("VOXEL_CELL_M", "10.0"))
    # A detection voxel that isn't refreshed within this many seconds resets to
    # 0 (disappears). Set 0 to keep voxels until explicitly cleared.
    VOXEL_RESET_AFTER = float(os.environ.get("VOXEL_RESET_AFTER", "3.0"))
    # Detection icons: a few CELL_M cubes vanish when the map is zoomed out, so
    # below VOXEL_ICON_ZOOM (MapLibre zoom level) and with at most
    # VOXEL_ICON_MAX voxels, the browser draws one fixed-size icon per group of
    # voxels instead (voxels closer than VOXEL_ICON_CLUSTER_M metres share an
    # icon). The sidebar toggle "Icons when zoomed out" switches it per viewer.
    VOXEL_ICON_ZOOM = float(os.environ.get("VOXEL_ICON_ZOOM", "14"))
    VOXEL_ICON_MAX = int(os.environ.get("VOXEL_ICON_MAX", "400"))
    VOXEL_ICON_CLUSTER_M = float(os.environ.get("VOXEL_ICON_CLUSTER_M", "150"))
    # Overlap: draw cubes seen by at least this many cameras (2 = actual
    # overlaps). Counts at/above OVERLAP_MAX_COUNT share the top colour ("4+").
    OVERLAP_MIN_COUNT = int(os.environ.get("OVERLAP_MIN_COUNT", "2"))
    OVERLAP_MAX_COUNT = int(os.environ.get("OVERLAP_MAX_COUNT", "4"))
    # Safety cap: if the overlap region would exceed this many cubes (a big
    # scene at a small cell size), cubes are merged into larger blocks so the
    # toggle stays fast and the payload stays sane. For a permanently finer or
    # coarser look on a given scene, change VOXEL_CELL_M instead.
    OVERLAP_MAX_CUBES = int(os.environ.get("OVERLAP_MAX_CUBES", "60000"))

    # --- Camera markers -----------------------------------------------
    # Radius of the 3D dome drawn at each camera, in metres. The flat marker
    # underneath is sized in pixels, so cameras stay visible when zoomed out.
    CAMERA_DOME_M = float(os.environ.get("CAMERA_DOME_M", "18"))

    # --- Camera hub (live scenes + cameras) ----------------------------
    # The hub (camera_service) is the source of truth for scenes and camera
    # poses. When enabled, the dashboard opens a websocket to it at startup,
    # imports everything, and re-imports whenever the hub says something
    # changed — no polling, no JSON files to copy around.
    #
    # HUB_WS_URL host, as seen FROM THIS SERVICE: localhost on the same machine,
    # the hub's LAN IP from another machine, the compose service name ("hub")
    # from a sibling container. Never 0.0.0.0 — that is only what it listens on.
    HUB_ENABLED = os.environ.get("HUB_ENABLED", "1").lower() not in ("0", "false", "no", "")
    HUB_WS_URL = os.environ.get("HUB_WS_URL", "ws://localhost:8765")
    # Same host, REST port. Used to build per-camera MJPEG/snapshot URLs.
    HUB_HTTP_URL = os.environ.get("HUB_HTTP_URL", "http://localhost:8080")
    # Delay between reconnection attempts while the hub is unreachable.
    HUB_RECONNECT_S = float(os.environ.get("HUB_RECONNECT_S", "5"))
    # Hub scene (id or name) to show at startup instead of "all scenes", e.g.
    # simu-11. The live voxels are placed in the box of the scene on the map, so
    # this must be the scene the detector sends. Picking in the UI overrides it.
    HUB_SCENE = os.environ.get("HUB_SCENE", "")
    # Socket timeout for the MJPEG/snapshot proxy. A live feed sends frames
    # continuously, so this doubles as a stall detector: a stream that goes
    # this long without a byte is dropped and the card says so.
    HUB_STREAM_TIMEOUT_S = float(os.environ.get("HUB_STREAM_TIMEOUT_S", "20"))

    # --- Video previews -----------------------------------------------
    # Folder (relative to the app, or absolute) holding per-camera clips.
    # Mounted as a volume by the root compose.yaml (service "dashboard"). Files are matched to cameras
    # by name — see video_library.py.
    VIDEO_FOLDER = os.environ.get("VIDEO_FOLDER", "video_source")
