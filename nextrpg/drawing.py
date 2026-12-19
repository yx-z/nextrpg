"""Images, shapes, text and the per-frame :class:`Canvas`.

Drawing is immediate-mode: every frame, the world's scenes draw onto a
:class:`Canvas` wrapping the window surface. Expensive surfaces (loaded
images, rendered text layouts, cropped sprite frames) are cached on the
objects that own them, so a stable world does not re-create surfaces each
frame the way a rebuild-everything immutable engine would.
"""

from __future__ import annotations

import os
import weakref
from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pygame
from pygame import SRCALPHA, Surface

from nextrpg.color import Color
from nextrpg.geometry import (
    Anchor,
    Direction,
    Padding,
    Rect,
    Size,
    Vec2,
)
from nextrpg.save import savable

if TYPE_CHECKING:
    from nextrpg.config import TextConfig


# ---------------------------------------------------------------------------
# Image loading
# ---------------------------------------------------------------------------


@lru_cache(maxsize=512)
def _load_surface(path: str, mtime: float) -> Surface:
    surface = pygame.image.load(path)
    if pygame.display.get_surface() is not None:
        surface = surface.convert_alpha()
    return surface


def load_surface(path: str | Path) -> Surface:
    resolved = os.fspath(path)
    try:
        mtime = os.path.getmtime(resolved)
    except OSError as exc:
        raise FileNotFoundError(f"Cannot load image: {path!r}") from exc
    return _load_surface(os.path.abspath(resolved), mtime)


def clear_caches() -> None:
    """Drop cached fonts, surfaces, text layouts and shape layers.

    Fonts and display-format surfaces become invalid after ``pygame.quit()``;
    :meth:`Game.close` calls this automatically. Call it yourself after a manual
    ``pygame.quit()`` before drawing again in the same process.
    """
    _load_surface.cache_clear()
    get_font.cache_clear()
    _render_text.cache_clear()
    _shape_layer.cache_clear()
    _layout.cache_clear()
    clear_scaled_cache()


# Surfaces pre-scaled for a high-DPI render target. Keys are weak so scaled
# copies disappear together with the source surface; each source keeps at most
# a handful of scales (window resize) and drops older ones.
_scaled_cache: weakref.WeakKeyDictionary[Surface, dict[int, Surface]] = (
    weakref.WeakKeyDictionary()
)


def clear_scaled_cache() -> None:
    """Drop pre-scaled surface copies (see :func:`clear_caches`)."""
    _scaled_cache.clear()


def _scaled_surface(surface: Surface, scale: float) -> Surface:
    if scale == 1.0:
        return surface
    key = round(scale * 10_000)
    per_source = _scaled_cache.get(surface)
    if per_source is not None:
        cached = per_source.get(key)
        if cached is not None:
            return cached
    else:
        per_source = {}
        _scaled_cache[surface] = per_source
    width = max(1, round(surface.get_width() * scale))
    height = max(1, round(surface.get_height() * scale))
    scaled = pygame.transform.smoothscale(surface, (width, height))
    if len(per_source) >= 4:
        per_source.clear()
    per_source[key] = scaled
    return scaled


@savable("nextrpg.drawing")
class Drawing:
    """An image that can be cropped, scaled and blitted."""

    def __init__(
        self,
        source: str | Path | Surface,
        *,
        crop: Rect | None = None,
    ) -> None:
        if isinstance(source, Surface):
            surface = source
            path: str | None = None
            crop_rect: tuple[float, float, float, float] | None = None
        else:
            path = os.fspath(source)
            surface = load_surface(path)
            crop_rect = None
            if crop is not None:
                bounded = crop.intersection(Rect(0, 0, surface.get_width(), surface.get_height()))
                if bounded is None:
                    raise ValueError(f"Crop {crop} lies outside {path!r}.")
                surface = surface.subsurface(pygame.Rect(bounded.as_int)).copy()
                crop_rect = (bounded.x, bounded.y, bounded.width, bounded.height)
        self.surface = surface
        self.source = path
        self.crop_rect = crop_rect

    @property
    def size(self) -> Size:
        return Size(self.surface.get_width(), self.surface.get_height())

    @property
    def width(self) -> float:
        return self.surface.get_width()

    @property
    def height(self) -> float:
        return self.surface.get_height()

    def crop(self, rect: Rect) -> Drawing:
        bounded = rect.intersection(Rect(0, 0, self.width, self.height))
        if bounded is None or bounded.width <= 0 or bounded.height <= 0:
            raise ValueError(f"Empty crop {rect} for drawing of size {self.size}.")
        surface = self.surface.subsurface(pygame.Rect(bounded.as_int)).copy()
        result = Drawing(surface)
        if self.source is not None:
            base_x, base_y = (self.crop_rect[0], self.crop_rect[1]) if self.crop_rect else (0.0, 0.0)
            inner = Rect(bounded.x + base_x, bounded.y + base_y, bounded.width, bounded.height)
            result = Drawing(self.source, crop=inner)
        return result

    def scale(self, size: Size) -> Drawing:
        surface = pygame.transform.smoothscale(
            self.surface, (max(1, round(size.width)), max(1, round(size.height)))
        )
        return Drawing(surface)

    def flip(self, *, horizontal: bool = False, vertical: bool = False) -> Drawing:
        return Drawing(pygame.transform.flip(self.surface, horizontal, vertical))

    def with_alpha(self, alpha: float) -> Drawing:
        surface = self.surface.copy()
        surface.set_alpha(round(max(0.0, min(1.0, alpha)) * 255))
        return Drawing(surface)

    def blit(
        self,
        canvas: Canvas,
        position: Vec2,
        *,
        anchor: Anchor = Anchor.TOP_LEFT,
        alpha: float = 1.0,
    ) -> None:
        if anchor is Anchor.TOP_LEFT:
            top_left = position
        else:
            top_left = position + anchor.offset(self.size)
        canvas.blit(self.surface, top_left, alpha=alpha)

    # -- saving ---------------------------------------------------------
    def to_save(self) -> dict[str, Any]:
        if self.source is None:
            raise ValueError(
                "Only drawings loaded from an image file can be saved."
            )
        return {
            "source": self.source,
            "crop": list(self.crop_rect) if self.crop_rect else None,
        }

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> Drawing:
        crop_data = data.get("crop")
        crop = Rect(*crop_data) if crop_data else None
        return cls(data["source"], crop=crop)


# ---------------------------------------------------------------------------
# Canvas
# ---------------------------------------------------------------------------

# Translucent rounded rectangles (buttons, bubbles, panels) are rendered once
# and re-blitted every frame. Large layers (full-screen dims) are not cached
# here to keep the cache small.
_SHAPE_CACHE_MAX_AREA = 200_000


@lru_cache(maxsize=256)
def _shape_layer(
    width: int,
    height: int,
    color: Color,
    radius: int,
    border_color: Color | None,
    border_width: int,
    draw_width: int,
) -> Surface:
    layer = Surface((width, height), SRCALPHA)
    Canvas._rect_raw(
        layer,
        Rect(0, 0, width, height),
        color,
        radius,
        border_color,
        border_width,
        draw_width,
    )
    return layer


class Canvas:
    """A thin drawing facade over a pygame surface.

    The surface may be larger than the logical game area: ``scale`` maps
    logical pixels (the 1280x720 design space every scene draws in) to surface
    pixels, and ``size`` reports the logical size. At ``scale == 1`` the
    methods are direct blits; above 1 (high-DPI windows) images are blitted
    from cached pre-scaled copies and text glyphs are rasterized at the larger
    font size, so UI text stays crisp instead of being upsampled.
    """

    def __init__(
        self,
        surface: Surface,
        *,
        scale: float = 1.0,
        logical_size: Size | None = None,
    ) -> None:
        self.surface = surface
        self.scale = float(scale)
        if logical_size is None:
            if self.scale != 1.0:
                logical_size = Size(
                    surface.get_width() / self.scale,
                    surface.get_height() / self.scale,
                )
            else:
                logical_size = Size(
                    surface.get_width(), surface.get_height()
                )
        self._logical_size = logical_size

    @property
    def size(self) -> Size:
        return self._logical_size

    @property
    def area(self) -> Rect:
        """The full canvas rectangle, useful for full-screen fills/overlays."""
        return Rect(0, 0, *self.size)

    def _blit_px(
        self,
        surface: Surface,
        pos: tuple[int, int],
        *,
        alpha: float,
        area: pygame.Rect | None,
    ) -> None:
        if alpha >= 0.999:
            if area is None:
                self.surface.blit(surface, pos)
            else:
                self.surface.blit(surface, pos, area=area)
        elif alpha > 0.001:
            # Temporarily set per-surface alpha instead of copying the whole
            # surface every frame; the previous value is restored afterwards.
            previous = surface.get_alpha()
            surface.set_alpha(round(alpha * 255))
            try:
                if area is None:
                    self.surface.blit(surface, pos)
                else:
                    self.surface.blit(surface, pos, area=area)
            finally:
                surface.set_alpha(previous)

    def blit_pixels(
        self,
        surface: Surface,
        pos: tuple[int, int],
        *,
        alpha: float = 1.0,
    ) -> None:
        """Blit a surface that is already sized for the physical canvas."""
        self._blit_px(surface, pos, alpha=alpha, area=None)

    def blit(
        self,
        image: Surface | Drawing,
        position: Vec2,
        *,
        alpha: float = 1.0,
        area: Rect | None = None,
    ) -> None:
        surface = image.surface if isinstance(image, Drawing) else image
        scale = self.scale
        if scale == 1.0:
            pos = (round(position.x), round(position.y))
            area_arg = pygame.Rect(area.as_int) if area is not None else None
            self._blit_px(surface, pos, alpha=alpha, area=area_arg)
            return
        pixel_surface = _scaled_surface(surface, scale)
        pos = (round(position.x * scale), round(position.y * scale))
        area_arg = None
        if area is not None:
            x0 = round(area.x * scale)
            y0 = round(area.y * scale)
            x1 = round((area.x + area.width) * scale)
            y1 = round((area.y + area.height) * scale)
            area_arg = pygame.Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))
        self._blit_px(pixel_surface, pos, alpha=alpha, area=area_arg)

    def fill(self, color: Color | None = None) -> None:
        self.surface.fill(color.rgba if color else (0, 0, 0, 255))

    def rect(
        self,
        rect: Rect,
        color: Color,
        *,
        radius: int = 0,
        border_color: Color | None = None,
        border_width: int = 0,
        width: int = 0,
    ) -> None:
        if rect.width <= 0 or rect.height <= 0:
            return
        if self.scale != 1.0:
            scale = self.scale
            rect = Rect(
                rect.x * scale,
                rect.y * scale,
                rect.width * scale,
                rect.height * scale,
            )
            radius = round(radius * scale)
            border_width = round(border_width * scale)
            width = round(width * scale)
        if color.a == 255 and (border_color is None or border_color.a == 255):
            self._rect_raw(self.surface, rect, color, radius, border_color, border_width, width)
            return
        w, h = max(1, round(rect.width)), max(1, round(rect.height))
        pos = (round(rect.x), round(rect.y))
        if w * h <= _SHAPE_CACHE_MAX_AREA:
            layer = _shape_layer(w, h, color, radius, border_color, border_width, width)
        else:
            layer = Surface((w, h), SRCALPHA)
            self._rect_raw(layer, Rect(0, 0, rect.width, rect.height), color, radius, border_color, border_width, width)
        self.surface.blit(layer, pos)

    @staticmethod
    def _rect_raw(
        target: Surface,
        rect: Rect,
        color: Color,
        radius: int,
        border_color: Color | None,
        border_width: int,
        width: int,
    ) -> None:
        pygame_rect = pygame.Rect(round(rect.x), round(rect.y), round(rect.width), round(rect.height))
        if color.a > 0:
            pygame.draw.rect(target, color.rgba, pygame_rect, width, border_radius=radius)
        if border_color is not None and border_width > 0:
            pygame.draw.rect(
                target,
                border_color.rgba,
                pygame_rect,
                border_width,
                border_radius=radius,
            )

    def polygon(self, points: Sequence[Vec2], color: Color) -> None:
        if len(points) < 3:
            return
        if self.scale != 1.0:
            scale = self.scale
            points = [Vec2(p.x * scale, p.y * scale) for p in points]
        if color.a == 255:
            pygame.draw.polygon(self.surface, color.rgba, [(p.x, p.y) for p in points])
            return
        min_x = min(p.x for p in points)
        min_y = min(p.y for p in points)
        max_x = max(p.x for p in points)
        max_y = max(p.y for p in points)
        w, h = max(1, round(max_x - min_x) + 1), max(1, round(max_y - min_y) + 1)
        layer = Surface((w, h), SRCALPHA)
        pygame.draw.polygon(layer, color.rgba, [(p.x - min_x, p.y - min_y) for p in points])
        self.surface.blit(layer, (round(min_x), round(min_y)))

    def line(self, start: Vec2, end: Vec2, color: Color, width: int = 1) -> None:
        if self.scale != 1.0:
            scale = self.scale
            start = Vec2(start.x * scale, start.y * scale)
            end = Vec2(end.x * scale, end.y * scale)
            width = max(1, round(width * scale))
        if color.a == 255:
            pygame.draw.line(self.surface, color.rgba, start.as_int, end.as_int, width)
            return
        min_x, min_y = min(start.x, end.x), min(start.y, end.y)
        w = max(1, round(abs(end.x - start.x)) + width + 1)
        h = max(1, round(abs(end.y - start.y)) + width + 1)
        layer = Surface((w, h), SRCALPHA)
        offset = Vec2(min_x, min_y)
        pygame.draw.line(
            layer,
            color.rgba,
            (start - offset).as_int,
            (end - offset).as_int,
            width,
        )
        self.surface.blit(layer, (round(min_x), round(min_y)))

    def circle(self, center: Vec2, radius: float, color: Color, width: int = 0) -> None:
        if self.scale != 1.0:
            scale = self.scale
            center = Vec2(center.x * scale, center.y * scale)
            radius *= scale
            width = round(width * scale)
        if color.a == 255:
            pygame.draw.circle(self.surface, color.rgba, center.as_int, round(radius), width)
            return
        r = round(radius) + width + 1
        layer = Surface((r * 2, r * 2), SRCALPHA)
        pygame.draw.circle(layer, color.rgba, (r, r), round(radius), width)
        self.surface.blit(layer, (round(center.x - r), round(center.y - r)))

    @contextmanager
    def clip(self, rect: Rect | None) -> Generator[None, None, None]:
        old = self.surface.get_clip()
        if rect is not None:
            if self.scale != 1.0:
                scale = self.scale
                rect = Rect(
                    rect.x * scale,
                    rect.y * scale,
                    rect.width * scale,
                    rect.height * scale,
                )
            self.surface.set_clip(pygame.Rect(rect.as_int))
        try:
            yield
        finally:
            self.surface.set_clip(old)


def blur_surface(surface: Surface, factor: int = 8) -> Surface:
    """Cheap box blur by down- and up-scaling."""
    w, h = surface.get_size()
    if w <= 0 or h <= 0:
        return surface
    small = pygame.transform.smoothscale(surface, (max(1, w // factor), max(1, h // factor)))
    return pygame.transform.smoothscale(small, (w, h))


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


@lru_cache(maxsize=128)
def get_font(family: str, size: int, bold: bool = False, italic: bool = False) -> pygame.font.Font:
    if not pygame.font.get_init():
        pygame.font.init()
    if family and os.path.isfile(family):
        font = pygame.font.Font(family, size)
        font.set_bold(bold)
        font.set_italic(italic)
        return font
    if family:
        # SysFont resolves the real bold/italic face (e.g. msjhbd.ttc for
        # "Microsoft JhengHei") instead of synthetically emboldening the light
        # face, which looked smeared at UI sizes.
        return pygame.font.SysFont(family, size, bold, italic)
    return pygame.font.Font(None, size)


@lru_cache(maxsize=4096)
def _render_text(
    text: str, style: TextConfig, scale: float = 1.0
) -> Surface:
    pixel_size = max(1, round(style.size * scale))
    font = get_font(style.font, pixel_size, style.bold, style.italic)
    surface = font.render(text, True, style.color.rgb)
    if style.color.a < 255:
        surface.set_alpha(style.color.a)
    return surface


def _tokens(content: str) -> Iterator[str]:
    """Split text into breakable tokens: words, spaces, CJK chars, newlines."""
    buffer: list[str] = []
    for char in content:
        if char == "\n":
            if buffer:
                yield "".join(buffer)
                buffer.clear()
            yield "\n"
        elif char == " ":
            if buffer:
                yield "".join(buffer)
                buffer.clear()
            yield " "
        elif ord(char) >= 0x2E80:
            if buffer:
                yield "".join(buffer)
                buffer.clear()
            yield char
        else:
            buffer.append(char)
    if buffer:
        yield "".join(buffer)


@dataclass
class _Glyph:
    surface: Surface
    x: float
    y: float = 0.0
    text: str | None = None
    style: TextConfig | None = None
    is_drawing: bool = False
    line_spacing: int = 8


@dataclass(frozen=True)
class TextLayout:
    size: Size
    glyphs: tuple[_Glyph, ...]
    total_chars: int


@dataclass(frozen=True)
class _Run:
    content: str | Drawing
    style: TextConfig | None


class Text:
    """Immutable rich text: styled string runs and inline drawings."""

    def __init__(
        self,
        content: str | Drawing | Text,
        style: TextConfig | None = None,
    ) -> None:
        if isinstance(content, Text):
            runs = content.runs
            if style is not None:
                runs = tuple(_Run(run.content, run.style or style) for run in runs)
        elif isinstance(content, (str, Drawing)):
            runs = (_Run(content, style),)
        else:
            raise TypeError(f"Unsupported text content: {type(content).__name__}")
        self.runs = tuple(runs)

    def __add__(self, other: Text | str | Drawing) -> Text:
        if isinstance(other, (str, Drawing)):
            other = Text(other)
        if not isinstance(other, Text):
            return NotImplemented
        result = Text.__new__(Text)
        result.runs = self.runs + other.runs
        return result

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Text):
            return NotImplemented
        return self.runs == other.runs

    def __hash__(self) -> int:
        # Styles and contents are immutable, so equal Texts can share layouts.
        return hash(self.runs)

    def __radd__(self, other: str) -> Text:
        return Text(other) + self

    @property
    def plain_text(self) -> str:
        return "".join(r.content if isinstance(r.content, str) else "" for r in self.runs)

    def with_style(self, style: TextConfig) -> Text:
        result = Text.__new__(Text)
        result.runs = tuple(_Run(run.content, style) for run in self.runs)
        return result

    def layout(
        self,
        wrap: int | None = None,
        default_style: TextConfig | None = None,
    ) -> TextLayout:
        if default_style is None:
            from nextrpg.config import TextConfig

            default_style = TextConfig()
        return _layout(self, wrap, default_style)

    def size(
        self,
        wrap: int | None = None,
        default_style: TextConfig | None = None,
    ) -> Size:
        return self.layout(wrap, default_style).size

    def render(
        self,
        wrap: int | None = None,
        default_style: TextConfig | None = None,
    ) -> Surface:
        layout = self.layout(wrap, default_style)
        width = max(1, round(layout.size.width))
        height = max(1, round(layout.size.height))
        surface = Surface((width, height), SRCALPHA)
        for glyph in layout.glyphs:
            surface.blit(glyph.surface, (round(glyph.x), round(glyph.y)))
        return surface

    def draw(
        self,
        canvas: Canvas,
        position: Vec2,
        *,
        wrap: int | None = None,
        default_style: TextConfig | None = None,
        reveal: float | None = None,
        alpha: float = 1.0,
    ) -> None:
        layout = self.layout(wrap, default_style)
        remaining = layout.total_chars if reveal is None else max(0.0, reveal)
        scale = canvas.scale
        for glyph in layout.glyphs:
            if scale == 1.0:
                px = round(position.x + glyph.x)
                py = round(position.y + glyph.y)
            else:
                px = round((position.x + glyph.x) * scale)
                py = round((position.y + glyph.y) * scale)
            if glyph.text is not None and glyph.style is not None:
                if reveal is None:
                    surface = (
                        glyph.surface
                        if scale == 1.0
                        else _render_text(glyph.text, glyph.style, scale)
                    )
                    canvas._blit_px(surface, (px, py), alpha=alpha, area=None)
                    continue
                if remaining <= 0:
                    break
                if remaining >= len(glyph.text):
                    surface = (
                        glyph.surface
                        if scale == 1.0
                        else _render_text(glyph.text, glyph.style, scale)
                    )
                    canvas._blit_px(surface, (px, py), alpha=alpha, area=None)
                    remaining -= len(glyph.text)
                else:
                    prefix = glyph.text[: int(remaining)]
                    if prefix:
                        surface = (
                            _render_text(prefix, glyph.style)
                            if scale == 1.0
                            else _render_text(prefix, glyph.style, scale)
                        )
                        canvas._blit_px(surface, (px, py), alpha=alpha, area=None)
                    remaining = 0
                    break
            else:
                if reveal is not None:
                    if remaining <= 0:
                        break
                    remaining -= 1
                surface = (
                    glyph.surface
                    if scale == 1.0
                    else _scaled_surface(glyph.surface, scale)
                )
                canvas._blit_px(surface, (px, py), alpha=alpha, area=None)


@lru_cache(maxsize=1024)
def _layout(text: Text, wrap: int | None, default_style: TextConfig) -> TextLayout:
    max_width = float(wrap) if wrap else None
    lines: list[tuple[list[_Glyph], float, float, int]] = []
    current: list[_Glyph] = []
    cursor_x = 0.0
    line_height = 0.0
    line_spacing = default_style.line_spacing

    def finish_line() -> None:
        nonlocal current, cursor_x, line_height, line_spacing
        lines.append((current, cursor_x, line_height, line_spacing))
        current = []
        cursor_x = 0.0
        line_height = 0.0
        line_spacing = default_style.line_spacing

    def add_string(piece: str, style: TextConfig) -> None:
        nonlocal cursor_x, line_height, line_spacing
        surface = _render_text(piece, style)
        current.append(
            _Glyph(
                surface=surface,
                x=cursor_x,
                text=piece,
                style=style,
                line_spacing=style.line_spacing,
            )
        )
        cursor_x += surface.get_width()
        line_height = max(line_height, surface.get_height())
        line_spacing = max(line_spacing, style.line_spacing)

    def add_drawing(drawing: Drawing) -> None:
        nonlocal cursor_x, line_height
        current.append(
            _Glyph(
                surface=drawing.surface,
                x=cursor_x,
                is_drawing=True,
                line_spacing=default_style.line_spacing,
            )
        )
        cursor_x += drawing.width
        line_height = max(line_height, drawing.height)

    for run in text.runs:
        style = run.style or default_style
        if isinstance(run.content, Drawing):
            if max_width and current and cursor_x + run.content.width > max_width:
                finish_line()
            add_drawing(run.content)
            continue
        font = get_font(style.font, style.size, style.bold, style.italic)
        for token in _tokens(run.content):
            if token == "\n":
                finish_line()
                continue
            if token == " ":
                if not current:
                    continue
                space_width = font.size(" ")[0]
                if max_width and cursor_x + space_width > max_width:
                    finish_line()
                    continue
                add_string(" ", style)
                continue
            token_width = font.size(token)[0]
            if max_width and current and cursor_x + token_width > max_width:
                finish_line()
            if max_width and token_width > max_width:
                for char in token:
                    char_width = font.size(char)[0]
                    if current and cursor_x + char_width > max_width:
                        finish_line()
                    add_string(char, style)
            else:
                add_string(token, style)
    finish_line()

    placed: list[_Glyph] = []
    y_cursor = 0.0
    total_width = 0.0
    fallback_height = get_font(
        default_style.font, default_style.size, default_style.bold, default_style.italic
    ).get_height()
    for glyphs, width, height, spacing in lines:
        height = height or fallback_height
        for glyph in glyphs:
            glyph.y = y_cursor + height - glyph.surface.get_height()
            placed.append(glyph)
        total_width = max(total_width, width)
        y_cursor += height + spacing
    total_height = max(0.0, y_cursor - lines[-1][3]) if lines else 0.0
    total_chars = sum(
        len(glyph.text) if glyph.text is not None else 1 for glyph in placed
    )
    return TextLayout(
        size=Size(total_width, total_height),
        glyphs=tuple(placed),
        total_chars=total_chars,
    )


# ---------------------------------------------------------------------------
# Character drawings
# ---------------------------------------------------------------------------


class CharacterDrawing:
    """Base class for anything that can render a character sprite frame."""

    def frames(self, direction: Direction) -> tuple[Drawing, ...]:
        raise NotImplementedError

    def frame(self, direction: Direction, index: int) -> Drawing:
        frames = self.frames(direction)
        return frames[index % len(frames)]

    @property
    def size(self) -> Size:
        return self.frame(Direction.DOWN, 0).size

    @property
    def frame_size(self) -> Size:
        return self.size


@savable("nextrpg.static_character_drawing")
class StaticCharacterDrawing(CharacterDrawing):

    def __init__(self, drawing: str | Path | Drawing) -> None:
        self.drawing = drawing if isinstance(drawing, Drawing) else Drawing(drawing)

    def frames(self, direction: Direction) -> tuple[Drawing, ...]:
        return (self.drawing,)

    def to_save(self) -> dict[str, Any]:
        return {"drawing": self.drawing}

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> StaticCharacterDrawing:
        return cls(data["drawing"])


@savable("nextrpg.rpg_maker_character_drawing")
class RpgMakerCharacterDrawing(CharacterDrawing):
    """RPG Maker style sheet: 3 columns x 4 rows per character.

    Rows are ordered DOWN, LEFT, RIGHT, UP; columns are walk frames with the
    middle column being the idle pose. ``trim`` crops transparent margins of
    every cell.
    """

    _WALK_CYCLE = (1, 0, 1, 2)

    def __init__(
        self,
        sheet: str | Path | Drawing,
        trim: Padding | None = None,
        frame_duration: float | None = None,
    ) -> None:
        self.sheet = sheet if isinstance(sheet, Drawing) else Drawing(sheet)
        self.trim = trim or Padding()
        self._frame_duration = frame_duration
        self._frames: dict[Direction, tuple[Drawing, ...]] = {}

    @property
    def frame_duration(self) -> float:
        if self._frame_duration is not None:
            return self._frame_duration
        from nextrpg.config import CharacterConfig

        return CharacterConfig().frame_duration

    def frames(self, direction: Direction) -> tuple[Drawing, ...]:
        if direction not in self._frames:
            self._frames[direction] = self._build_frames(direction)
        return self._frames[direction]

    def _build_frames(self, direction: Direction) -> tuple[Drawing, ...]:
        cell_w = self.sheet.width / 3
        cell_h = self.sheet.height / 4
        row = direction.row
        result: list[Drawing] = []
        for index in self._WALK_CYCLE:
            cell = Rect(cell_w * index, cell_h * row, cell_w, cell_h)
            inner = Rect(
                cell.x + self.trim.left,
                cell.y + self.trim.top,
                cell.width - self.trim.horizontal,
                cell.height - self.trim.vertical,
            )
            result.append(self.sheet.crop(inner))
        return tuple(result)

    def to_save(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "trim": [
                self.trim.top,
                self.trim.right,
                self.trim.bottom,
                self.trim.left,
            ],
            "frame_duration": self._frame_duration,
        }

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> RpgMakerCharacterDrawing:
        return cls(
            data["sheet"],
            trim=Padding(*data["trim"]),
            frame_duration=data.get("frame_duration"),
        )
