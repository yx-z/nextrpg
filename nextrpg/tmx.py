"""Tiled (TMX) loading through pytmx with Pillow as the image backend.

pytmx only needs an ``image_loader`` that turns a tileset / image-layer image
into tile images. Here the images are plain Pillow images (or cropped tiles of
them) which :class:`~nextrpg.drawing.Drawing` accepts directly.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Final

from PIL import Image, ImageOps

# pytmx imports its optional default backend in its package __init__ and logs an
# error when that backend is not installed. nextrpg always passes its own
# Pillow-backed loader, so silence that optional-extra check while importing the
# core Tiled types.
_pytmx_logger = logging.getLogger("pytmx")
_previous_level: Final = _pytmx_logger.level
with contextlib.suppress(Exception):
    _pytmx_logger.setLevel(logging.CRITICAL)
from pytmx.pytmx import TiledImageLayer, TiledMap, TiledObject

_pytmx_logger.setLevel(_previous_level)

__all__ = ["TiledImageLayer", "TiledMap", "TiledObject", "load_tmx"]

type ImageRect = tuple[int, int, int, int]
type TileLoader = Callable[[ImageRect | None, object], Image.Image]


def _pil_image_loader(
    path: str, colorkey: str | None, **kwargs: object
) -> TileLoader:
    """Return pytmx's ``load(rect=None, flags=None)`` callable for ``path``."""
    del colorkey, kwargs

    def load(rect: ImageRect | None = None, flags: object = None) -> Image.Image:
        with Image.open(path) as opened:
            image = opened.convert("RGBA")
        if rect is not None:
            x, y, width, height = rect
            image = image.crop((x, y, x + width, y + height))
        if flags:
            if getattr(flags, "flipped_diagonally", False):
                image = image.transpose(Image.Transpose.TRANSPOSE)
            if getattr(flags, "flipped_horizontally", False):
                image = ImageOps.mirror(image)
            if getattr(flags, "flipped_vertically", False):
                image = ImageOps.flip(image)
        return image

    return load


@lru_cache(maxsize=32)
def load_tmx(path: str, mtime: float) -> TiledMap:
    """Parse ``path`` into a :class:`pytmx.TiledMap` (cached by mtime)."""
    del mtime
    return TiledMap(path, image_loader=_pil_image_loader)
