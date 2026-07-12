"""Optional: GeoServer features (WFS) into the deck.gl pipeline.

The WMS imagery toggle in the UI is browser-side and needs nothing here. This
module is for the *other* GeoServer integration: pulling vector features as
GeoJSON and drawing them as a deck.gl ``GeoJsonLayer``, so they flow through
the same ``LayerSpec`` machinery (and become toggleable) as the rest.

It is intentionally NOT wired into app startup, so the app never depends on a
reachable WFS to boot. To use it, call it from inside a ``SceneSource`` (or add
a new layer category) and emit the resulting spec.

Requires network access to your GeoServer. Uses only the standard library.

Example
-------
    from geoserver_client import fetch_wfs_geojson, geojson_layer_spec

    geojson = fetch_wfs_geojson(
        "https://ahocevar.com/geoserver/wfs",
        type_name="topp:states",
        max_features=200,
    )
    spec = geojson_layer_spec(geojson)        # -> LayerSpec
    socketio.emit("dynamic_layer", spec.to_dict())   # push it live, or
    # return it from PyDeckMap.build() to make it a normal toggle layer.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from models import LayerSpec


def fetch_wfs_geojson(
    base_url: str,
    type_name: str,
    *,
    max_features: int = 1000,
    srs: str = "EPSG:4326",
    bbox: tuple[float, float, float, float] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Return a GeoJSON FeatureCollection from a GeoServer WFS endpoint.

    ``base_url`` is e.g. ``https://host/geoserver/wfs``. ``type_name`` is the
    qualified layer, e.g. ``workspace:layer``. ``bbox`` is optional spatial
    filtering as (minx, miny, maxx, maxy) in ``srs``.
    """
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": type_name,
        "outputFormat": "application/json",
        "srsName": srs,
        "count": str(max_features),
    }
    if bbox is not None:
        params["bbox"] = ",".join(str(v) for v in bbox) + f",{srs}"

    url = f"{base_url}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (trusted URL)
        return json.load(resp)


def geojson_layer_spec(
    geojson: dict[str, Any],
    layer_id: str = "geoserver_features",
    color: tuple[int, int, int] = (155, 140, 255),
) -> LayerSpec:
    """Wrap a GeoJSON FeatureCollection as a deck.gl GeoJsonLayer spec.

    The ``data`` here is the FeatureCollection object itself (deck.gl's
    GeoJsonLayer accepts that directly); ``deck_layers.js`` passes it straight
    through.
    """
    r, g, b = color
    return LayerSpec(
        id=layer_id,
        deck_type="GeoJsonLayer",
        data=geojson,  # type: ignore[arg-type]  # GeoJsonLayer takes the FC object
        props={
            "stroked": True,
            "filled": True,
            "getFillColor": [r, g, b, 70],
            "getLineColor": [r, g, b],
            "lineWidthUnits": "pixels",
            "getLineWidth": 1.5,
            "lineWidthMinPixels": 1,
            "pickable": True,
        },
    )
