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

    # --- Frustum overlap analysis (frustum_overlap.py) ----------------
    # Voxel edge length in metres. 0 = pick automatically so the result stays
    # under OVERLAP_MAX_VOXELS. Set it explicitly (e.g. 100) if you want a
    # fixed resolution regardless of scene size.
    OVERLAP_CELL_M = float(os.environ.get("OVERLAP_CELL_M", "0"))
    # Upper bound on voxels shipped to the browser. Higher = finer detail but a
    # heavier socket payload; the cell size is doubled until it fits.
    OVERLAP_MAX_VOXELS = int(os.environ.get("OVERLAP_MAX_VOXELS", "90000"))
    # Lowest coverage count to draw. 2 (default) = only where frustums actually
    # overlap. 1 also paints single-camera coverage, which is just "the inside
    # of a frustum" — on a wide scene that is tens of thousands of voxels of
    # haze that hides the overlaps you came to see. 0 additionally fills empty
    # space (noisy; small scenes only).
    OVERLAP_MIN_COUNT = int(os.environ.get("OVERLAP_MIN_COUNT", "2"))
    # Counts at or above this share the top colour, i.e. "4+".
    OVERLAP_MAX_COUNT = int(os.environ.get("OVERLAP_MAX_COUNT", "4"))
    # Altitude band to analyse, in metres. Z_MIN doubles as the ground cut.
    # Leave Z_MAX empty for "as high as the frustums reach"; set both to a thin
    # band (e.g. 0 and 20) to get a flat ground-coverage map instead of a volume.
    OVERLAP_Z_MIN = float(os.environ.get("OVERLAP_Z_MIN", "0"))
    _z_max = os.environ.get("OVERLAP_Z_MAX", "").strip()
    OVERLAP_Z_MAX = float(_z_max) if _z_max else None

    # --- Camera markers -----------------------------------------------
    # Radius of the 3D dome drawn at each camera, in metres. The flat marker
    # underneath is sized in pixels, so cameras stay visible when zoomed out.
    CAMERA_DOME_M = float(os.environ.get("CAMERA_DOME_M", "18"))

    # --- Video previews -----------------------------------------------
    # Folder (relative to the app, or absolute) holding per-camera clips.
    # Mounted as a volume in docker-compose.yml. Files are matched to cameras
    # by name — see video_library.py.
    VIDEO_FOLDER = os.environ.get("VIDEO_FOLDER", "video_source")
