"""NumPy by default, PyTorch on request.

The detection maths (motion.py, raycast.py, detect.py) is written ONCE, against
a small namespace called `xp`. This file is that namespace, twice: the NumPy
one, and a PyTorch one with the same method names. Nothing else in the project
imports torch, so a machine without it never notices.

Every method below is one line. The list is also the complete inventory of
array operations the detector needs, which is why it is spelled out instead of
forwarding everything blindly.

Two number types are used:
    pixels  float32  images and their differences (plenty for 0..255)
    reals   float64  ray geometry (float32 on Apple MPS, which has no float64)
"""
from __future__ import annotations

import numpy as np


class NumpyBackend:
    name = "numpy"
    device = "cpu"

    # -- getting data in and out -------------------------------------------
    def pixels(self, image):
        return np.asarray(image, dtype=np.float32)

    def reals(self, values):
        return np.asarray(values, dtype=np.float64)

    def numpy(self, x):
        return np.asarray(x)

    # -- making arrays -----------------------------------------------------
    def arange(self, n):
        return np.arange(n, dtype=np.int64)

    def zeros(self, n):
        return np.zeros(n, dtype=np.float64)

    def full(self, n, value):
        return np.full(n, value, dtype=np.float64)

    # -- element by element ------------------------------------------------
    abs = staticmethod(np.abs)
    floor = staticmethod(np.floor)
    ceil = staticmethod(np.ceil)
    sqrt = staticmethod(np.sqrt)
    minimum = staticmethod(np.minimum)
    maximum = staticmethod(np.maximum)
    where = staticmethod(np.where)

    def clip(self, x, lo, hi):
        return np.clip(x, lo, hi)

    def integers(self, x):
        return x.astype(np.int64)

    # -- reshaping, counting, searching ------------------------------------
    def repeat(self, x, counts):
        return np.repeat(x, counts)

    def cumsum(self, x):
        return np.cumsum(x)

    def concatenate(self, parts):
        return np.concatenate(parts)

    def stack(self, parts, axis=0):
        return np.stack(parts, axis=axis)

    def unique(self, x):
        return np.unique(x)

    def unique_counts(self, x):
        return np.unique(x, return_counts=True)

    def searchsorted(self, sorted_values, x):
        return np.searchsorted(sorted_values, x)

    def bincount(self, x, weights=None, minlength=0):
        return np.bincount(x, weights=weights, minlength=minlength)

    def nonzero(self, mask):
        return np.nonzero(mask)

    def count_nonzero(self, mask) -> int:
        return int(np.count_nonzero(mask))

    # -- the two image helpers ---------------------------------------------
    def block_max(self, image, block: int):
        """Largest value in each block x block tile (ragged edges trimmed)."""
        h, w = image.shape
        h, w = h - h % block, w - w % block
        tiles = image[:h, :w].reshape(h // block, block, w // block, block)
        return tiles.max(axis=(1, 3))

    def block_sum(self, image, block: int):
        """Sum of each block x block tile (ragged edges trimmed)."""
        h, w = image.shape
        h, w = h - h % block, w - w % block
        return image[:h, :w].reshape(h // block, block, w // block, block).sum(axis=(1, 3))

    def top_k(self, values, k: int):
        """Indices of the k largest values (in no particular order)."""
        return np.argpartition(values, -k)[-k:]


class TorchBackend:
    name = "torch"

    def __init__(self, device: str = "auto"):
        import torch  # only imported when the config asks for it

        self.torch = torch
        if device == "auto":
            if torch.cuda.is_available():
                device = "cuda"
            elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                device = "mps"
            else:
                device = "cpu"
        self.device = device
        self._pix = torch.float32
        self._real = torch.float32 if device == "mps" else torch.float64
        # inference only: never build autograd graphs
        torch.set_grad_enabled(False)

        self.abs = torch.abs
        self.floor = torch.floor
        self.ceil = torch.ceil
        self.sqrt = torch.sqrt
        self.minimum = torch.minimum
        self.maximum = torch.maximum
        self.where = torch.where

    # -- getting data in and out -------------------------------------------
    def pixels(self, image):
        # torch.tensor copies: decoded frames are read-only arrays
        return self.torch.tensor(image, dtype=self._pix, device=self.device)

    def reals(self, values):
        return self.torch.as_tensor(values, dtype=self._real, device=self.device)

    def numpy(self, x):
        return x.detach().cpu().numpy()

    # -- making arrays -----------------------------------------------------
    def arange(self, n):
        return self.torch.arange(int(n), dtype=self.torch.int64, device=self.device)

    def zeros(self, n):
        return self.torch.zeros(int(n), dtype=self._real, device=self.device)

    def full(self, n, value):
        return self.torch.full((int(n),), float(value), dtype=self._real, device=self.device)

    # -- element by element ------------------------------------------------
    def clip(self, x, lo, hi):
        return self.torch.clamp(x, min=lo, max=hi)

    def integers(self, x):
        return x.to(self.torch.int64)

    # -- reshaping, counting, searching ------------------------------------
    def repeat(self, x, counts):
        return self.torch.repeat_interleave(x, counts)

    def cumsum(self, x):
        return self.torch.cumsum(x, dim=0)

    def concatenate(self, parts):
        return self.torch.cat(list(parts))

    def stack(self, parts, axis=0):
        return self.torch.stack(list(parts), dim=axis)

    def unique(self, x):
        return self.torch.unique(x, sorted=True)

    def unique_counts(self, x):
        return self.torch.unique(x, sorted=True, return_counts=True)

    def searchsorted(self, sorted_values, x):
        return self.torch.searchsorted(sorted_values, x)

    def bincount(self, x, weights=None, minlength=0):
        return self.torch.bincount(x, weights=weights, minlength=int(minlength))

    def nonzero(self, mask):
        return self.torch.nonzero(mask, as_tuple=True)

    def count_nonzero(self, mask) -> int:
        return int(self.torch.count_nonzero(mask))

    # -- the two image helpers ---------------------------------------------
    def block_max(self, image, block: int):
        h, w = image.shape
        h, w = h - h % block, w - w % block
        tiles = image[:h, :w].reshape(h // block, block, w // block, block)
        return tiles.amax(dim=(1, 3))

    def block_sum(self, image, block: int):
        h, w = image.shape
        h, w = h - h % block, w - w % block
        return image[:h, :w].reshape(h // block, block, w // block, block).sum(dim=(1, 3))

    def top_k(self, values, k: int):
        return self.torch.topk(values, int(k)).indices


def get_backend(name: str = "numpy", device: str = "auto"):
    """`numpy` or `torch`. Torch missing is a clear error, not a silent fallback:
    if the config asks for the GPU and quietly gets the CPU, nobody finds out
    until the field."""
    name = (name or "numpy").lower()
    if name == "numpy":
        return NumpyBackend()
    if name == "torch":
        try:
            return TorchBackend(device)
        except ImportError as exc:
            raise RuntimeError(
                "backend: torch is set in the config but PyTorch is not installed "
                "(pip install torch, or set backend: numpy)"
            ) from exc
    raise ValueError(f"unknown backend {name!r} (expected 'numpy' or 'torch')")
