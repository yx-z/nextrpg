"""Tiled (TMX) loading through pytmx with Pillow as the image backend.

pytmx only needs an ``image_loader`` that turns a tileset / image-layer image
into tile images; the default helper is pygame-specific. Here the images are
plain Pillow images (or cropped tiles of them) which :class:`~nextrpg.drawing.Drawing`
accepts directly.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from PIL import Image, ImageOps

# pytmx's package __init__ eagerly imports its pygame helper and logs an error
# when pygame is not installed. nextrpg does not use pygame, so hush that
# optional-extra check while importing the core Tiled types.
_pytmx_logger = logging.getLogger("pytmx")
_previous_level = _pytmx_logger.level
_pytmx_logger.setLevel(logging.CRITICAL)
try:
    from pytmx.pytmx import TiledImageLayer, TiledMap, TiledObject
finally:
    _pytmx_logger.setLevel(_previous_level)

__all__ = ["TiledImageLayer", "TiledMap", "TiledObject", "load_tmx"]


def _pil_image_loader(path: str, colorkey: str | None = None, **kwargs: object):
    """Return pytmx's ``load(rect=None, flags=None)`` callable for ``path``."""

    def load(rect: tuple[int, int, int, int] | None = None, flags: object = None) -> Image.Image:
        with Image.open(path) as opened:
            image = opened.convert("RGBA")
        if rect is not None:
            x, y, width, height = rect
            image = image.crop((int(x), int(y), int(x) + int(width), int(y) + int(height)))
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
