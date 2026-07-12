"""Runtime configuration, read from environment variables.

Everything here has a sensible default so the app runs with zero setup,
but each value can be overridden (see docker-compose.yml).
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

    # --- Real-time push demo (server -> client sphere) ----------------
    SPHERE_HZ = float(os.environ.get("SPHERE_HZ", "10"))  # frames per second

    # --- Future: video previews ---------------------------------------
    # Folder (relative to the app, or absolute) that holds per-camera video
    # clips. Mounted as a volume in docker-compose.yml. Not used yet; wired
    # for the upcoming camera-preview feature (see README).
    VIDEO_FOLDER = os.environ.get("VIDEO_FOLDER", "videos")
