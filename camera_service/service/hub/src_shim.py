"""Make ``from src.scene import Scene`` / ``from src.camera import Camera`` work.

The vendored ``visualize.py`` and ``map_manager.py`` are kept byte for byte as
supplied, which means they import from the project's ``src`` package. That
package is not always on the path — the hub runs standalone in its own
container — and patching the files would mean re-patching every time they are
refreshed from upstream.

So instead of editing them, this registers a stand-in ``src`` package pointing
at ``scene_model``, and only when the real one is not importable. Import order
therefore is:

    real src.scene / src.camera   ->  used untouched, nothing is registered
    absent, or broken             ->  scene_model's compatible classes

``install()`` is called once, before anything imports the vendored modules.
"""
from __future__ import annotations

import importlib
import logging
import sys
import types

log = logging.getLogger("src_shim")

_INSTALLED: bool | None = None


def _real_src_works() -> bool:
    """True only if BOTH names the vendored files need actually import.

    A half working package is worse than none: the vendored module would fail
    at import time with an error about ``src`` that says nothing about the real
    cause, which is exactly the failure this exists to prevent.
    """
    try:
        scene_mod = importlib.import_module("src.scene")
        camera_mod = importlib.import_module("src.camera")
    except Exception as exc:
        log.debug("real src package unusable (%s: %s)", type(exc).__name__, exc)
        return False
    return hasattr(scene_mod, "Scene") and hasattr(camera_mod, "Camera")


def install() -> str:
    """Returns which implementation the vendored code will end up using."""
    global _INSTALLED
    if _INSTALLED is not None:
        return "project" if _INSTALLED else "builtin"

    if _real_src_works():
        _INSTALLED = True
        log.info("using the project's own src.scene / src.camera")
        return "project"

    import scene_model

    package = types.ModuleType("src")
    package.__path__ = []  # marks it as a package so submodule imports resolve

    scene_mod = types.ModuleType("src.scene")
    scene_mod.Scene = scene_model.Scene

    camera_mod = types.ModuleType("src.camera")
    camera_mod.Camera = scene_model.Camera

    package.scene = scene_mod
    package.camera = camera_mod

    # Do not clobber a partially importable real package in sys.modules.
    sys.modules.setdefault("src", package)
    sys.modules["src.scene"] = scene_mod
    sys.modules["src.camera"] = camera_mod

    _INSTALLED = False
    log.info("project src package not available; vendored code will use scene_model")
    return "builtin"
