"""Images, shapes, text and the per-frame :class:`Canvas`.

Rendering is GPU-backed through :mod:`nextrpg.gpu` (pyglet/OpenGL): every
:class:`~nextrpg.gpu.Surface` is an RGBA texture, shapes are signed-distance
shader quads, images and text are textured quads and the Gaussian blur is a
two-pass shader. Images and fonts are rasterized with Pillow.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PIL import Image, ImageDraw, ImageFont

from nextrpg import gpu
from nextrpg.color import Color
from nextrpg.geometry import (
    Anchor,
    Direction,
    Padding,
    Rect,
    Size,
    Vec2,
)
from nextrpg.gpu import Surface
from nextrpg.save import savable

if TYPE_CHECKING:
    from nextrpg.config import TextConfig


# ---------------------------------------------------------------------------
# Image loading
# ---------------------------------------------------------------------------


@lru_cache(maxsize=512)
def _load_surface(path: str, mtime: float) -> Surface:
    with Image.open(path) as image:
        return gpu.surface_from_pil(image)


def load_surface(path: str | Path) -> Surface:
    resolved = os.fspath(path)
    try:
        mtime = os.path.getmtime(resolved)
    except OSError as exc:
        raise FileNotFoundError(f"Cannot load image: {path!r}") from exc
    return _load_surface(os.path.abspath(resolved), mtime)


def clear_caches() -> None:
    """Drop cached images, fonts, text layouts and parsed assets."""
    _load_surface.cache_clear()
    _render_text.cache_clear()
    _layout.cache_clear()
    _pil_font.cache_clear()
    _font_file.cache_clear()
    clear_scaled_cache()


def clear_scaled_cache() -> None:
    """Kept for API compatibility; GPU scaling needs no cached copies."""


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------


@savable("nextrpg.drawing")
class Drawing:
    """An image that can be cropped, scaled, flipped and blitted."""

    _surface: Surface
    source: str | None
    crop_rect: tuple[float, float, float, float] | None
    logical_size: Size
    _source_logical_size: Size | None
    _src_rect: tuple[int, int, int, int]
    _alpha: float | None
    _flip_h: bool
    _flip_v: bool
    _resampled: bool

    def __init__(
        self,
        source: str | Path | Surface | Image.Image | Drawing,
        *,
        crop: Rect | None = None,
        logical_size: Size | None = None,
    ) -> None:
        self._alpha: float | None = None
        self._flip_h = False
        self._flip_v = False
        self._resampled = False
        if isinstance(source, Drawing):
            self._surface = source._surface
            self.source = source.source
            self.crop_rect = source.crop_rect
            self.logical_size = logical_size or source.logical_size
            self._source_logical_size = source._source_logical_size
            self._src_rect = source._src_rect
            return
        if isinstance(source, Surface):
            surface = source
            path: str | None = None
            crop_rect: tuple[float, float, float, float] | None = None
            if logical_size is None:
                logical_size = Size(surface.width, surface.height)
            source_logical_size: Size | None = None
        elif isinstance(source, Image.Image):
            surface = gpu.surface_from_pil(source)
            path = None
            crop_rect = None
            source_logical_size = None
            if logical_size is None:
                logical_size = Size(surface.width, surface.height)
        else:
            path = os.fspath(source)
            surface = load_surface(path)
            if logical_size is None:
                logical_size = Size(surface.width, surface.height)
            source_logical_size = logical_size
            crop_rect = None
            if crop is not None:
                bounded = crop.intersection(
                    Rect(0, 0, logical_size.width, logical_size.height)
                )
                if bounded is None or bounded.width <= 0 or bounded.height <= 0:
                    raise ValueError(f"Crop {crop} lies outside {path!r}.")
                kx = surface.width / logical_size.width
                ky = surface.height / logical_size.height
                self._surface = surface
                self.source = path
                self.crop_rect = (bounded.x, bounded.y, bounded.width, bounded.height)
                self.logical_size = Size(bounded.width, bounded.height)
                self._source_logical_size = source_logical_size
                self._src_rect = (
                    round(bounded.x * kx),
                    round(bounded.y * ky),
                    max(1, round(bounded.width * kx)),
                    max(1, round(bounded.height * ky)),
                )
                return
        self._surface = surface
        self.source = path
        self.crop_rect = crop_rect
        self.logical_size = logical_size
        self._source_logical_size = source_logical_size
        self._src_rect = (0, 0, surface.width, surface.height)

    # -- properties -----------------------------------------------------
    @property
    def size(self) -> Size:
        return self.logical_size

    @property
    def width(self) -> float:
        return self.logical_size.width

    @property
    def height(self) -> float:
        return self.logical_size.height

    @property
    def surface(self) -> Surface:
        """The pixel surface backing this drawing (materialized if needed)."""
        sx, sy, sw, sh = self._src_rect
        full = (sx, sy, sw, sh) == (0, 0, self._surface.width, self._surface.height)
        if full and not (self._flip_h or self._flip_v or self._resampled):
            return self._surface
        target_w, target_h = (
            (round(self.logical_size.width), round(self.logical_size.height))
            if self._resampled
            else (sw, sh)
        )
        result = Surface((max(1, target_w), max(1, target_h)))
        gpu.blit_texture(
            result,
            self._surface.texture,
            (0.0, 0.0, float(result.width), float(result.height)),
            self._src_rect,
            (self._surface.width, self._surface.height),
            alpha=self._alpha if self._alpha is not None else 1.0,
            flip_h=self._flip_h,
            flip_v=self._flip_v,
        )
        return result

    @property
    def src_rect(self) -> tuple[int, int, int, int]:
        return self._src_rect

    @property
    def flip_flags(self) -> tuple[bool, bool]:
        return self._flip_h, self._flip_v

    @property
    def alpha_factor(self) -> float:
        return 1.0 if self._alpha is None else self._alpha

    # -- transformations ------------------------------------------------
    def _clone(self, **updates: Any) -> Drawing:
        result = Drawing.__new__(Drawing)
        result._surface = self._surface
        result._alpha = self._alpha
        result._flip_h = self._flip_h
        result._flip_v = self._flip_v
        result._resampled = self._resampled
        result.source = self.source
        result.crop_rect = self.crop_rect
        result.logical_size = self.logical_size
        result._source_logical_size = self._source_logical_size
        result._src_rect = self._src_rect
        for key, value in updates.items():
            setattr(result, key, value)
        return result

    def crop(self, rect: Rect) -> Drawing:
        bounded = rect.intersection(Rect(0, 0, self.width, self.height))
        if bounded is None or bounded.width <= 0 or bounded.height <= 0:
            raise ValueError(f"Empty crop {rect} for drawing of size {self.size}.")
        if self.source is not None:
            base_x, base_y = (
                (self.crop_rect[0], self.crop_rect[1]) if self.crop_rect else (0.0, 0.0)
            )
            inner = Rect(
                bounded.x + base_x,
                bounded.y + base_y,
                bounded.width,
                bounded.height,
            )
            source_logical = self._source_logical_size or Size(
                self._surface.width, self._surface.height
            )
            kx = self._surface.width / source_logical.width
            ky = self._surface.height / source_logical.height
            return self._clone(
                crop_rect=(inner.x, inner.y, inner.width, inner.height),
                logical_size=Size(bounded.width, bounded.height),
                _src_rect=(
                    round(inner.x * kx),
                    round(inner.y * ky),
                    max(1, round(inner.width * kx)),
                    max(1, round(inner.height * ky)),
                ),
            )
        sx, sy, sw, sh = self._src_rect
        kx, ky = sw / self.width, sh / self.height
        return self._clone(
            source=None,
            crop_rect=None,
            logical_size=Size(bounded.width, bounded.height),
            _src_rect=(
                sx + round(bounded.x * kx),
                sy + round(bounded.y * ky),
                max(1, round(bounded.width * kx)),
                max(1, round(bounded.height * ky)),
            ),
        )

    def scale(self, size: Size) -> Drawing:
        return self._clone(
            _resampled=True,
            source=None,
            crop_rect=None,
            logical_size=size,
        )

    def flip(self, *, horizontal: bool = False, vertical: bool = False) -> Drawing:
        return self._clone(
            _flip_h=self._flip_h != horizontal,
            _flip_v=self._flip_v != vertical,
        )

    def with_alpha(self, alpha: float) -> Drawing:
        return self._clone(
            _alpha=max(0.0, min(1.0, alpha)) * self.alpha_factor,
        )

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
        canvas.blit(self, top_left, alpha=alpha, display_size=self.size)

    # -- saving ---------------------------------------------------------
    def to_save(self) -> dict[str, Any]:
        if self.source is None:
            raise ValueError("Only drawings loaded from an image file can be saved.")
        data: dict[str, Any] = {
            "source": self.source,
            "crop": list(self.crop_rect) if self.crop_rect else None,
        }
        pixel = Size(self._src_rect[2], self._src_rect[3])
        if self.logical_size != pixel:
            data["logical_size"] = [self.logical_size.width, self.logical_size.height]
        return data

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> Drawing:
        crop_data = data.get("crop")
        crop = Rect(*crop_data) if crop_data else None
        logical_data = data.get("logical_size")
        logical = Size(*logical_data) if logical_data else None
        return cls(data["source"], crop=crop, logical_size=logical)


# ---------------------------------------------------------------------------
# Canvas
# ---------------------------------------------------------------------------


class Canvas:
    """Immediate-mode drawing facade over a GPU :class:`Surface`."""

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
                    surface.width / self.scale, surface.height / self.scale
                )
            else:
                logical_size = Size(surface.width, surface.height)
        self._logical_size = logical_size
        self._clip: tuple[float, float, float, float] | None = None

    @property
    def size(self) -> Size:
        return self._logical_size

    @property
    def area(self) -> Rect:
        return Rect(0, 0, *self.size)

    def _apply_clip(self) -> None:
        if self._clip is None:
            gpu.set_scissor(self.surface, None)
        else:
            x, y, w, h = self._clip
            gpu.set_scissor(
                self.surface,
                (x * self.scale, y * self.scale, w * self.scale, h * self.scale),
            )

    def _blit_px(
        self,
        surface: Surface,
        pos: tuple[int, int],
        *,
        alpha: float,
        area: Rect | tuple[int, int, int, int] | None,
    ) -> None:
        src: tuple[float, float, float, float]
        if area is None:
            src = (0.0, 0.0, float(surface.width), float(surface.height))
            w, h = surface.width, surface.height
        elif isinstance(area, Rect):
            src = (area.x, area.y, area.width, area.height)
            w, h = round(area.width), round(area.height)
        else:
            left, top, width, height = area
            src = (float(left), float(top), float(width), float(height))
            w, h = width, height
        effective = alpha * (surface._alpha / 255.0)
        if effective <= 0 or w <= 0 or h <= 0:
            return
        self._apply_clip()
        gpu.blit_texture(
            self.surface,
            surface.texture,
            (float(pos[0]), float(pos[1]), float(w), float(h)),
            src,
            (surface.width, surface.height),
            alpha=effective,
        )
        self._apply_clip()

    def blit_pixels(
        self,
        surface: Surface,
        pos: tuple[int, int],
        *,
        alpha: float = 1.0,
    ) -> None:
        """Blit a surface already sized for the physical canvas."""
        self._blit_px(surface, pos, alpha=alpha, area=None)

    def blit(
        self,
        image: Surface | Drawing,
        position: Vec2,
        *,
        alpha: float = 1.0,
        area: Rect | None = None,
        display_size: Size | None = None,
    ) -> None:
        if isinstance(image, Drawing):
            surface = image._surface
            if display_size is None:
                display_size = (
                    Size(area.width, area.height) if area is not None else image.size
                )
            sx, sy, sw, sh = image.src_rect
            factor = image.alpha_factor
            flip_h, flip_v = image.flip_flags
            src_size = (surface.width, surface.height)
            if area is not None:
                kx, ky = sw / image.width, sh / image.height
                sx += round(area.x * kx)
                sy += round(area.y * ky)
                sw = max(1, round(area.width * kx))
                sh = max(1, round(area.height * ky))
        else:
            surface = image
            if display_size is None:
                display_size = (
                    Size(area.width, area.height)
                    if area is not None
                    else Size(surface.width, surface.height)
                )
            sx, sy, sw, sh = 0, 0, surface.width, surface.height
            factor = 1.0
            flip_h = flip_v = False
            src_size = (surface.width, surface.height)
            if area is not None:
                sx, sy = round(area.x), round(area.y)
                sw, sh = round(area.width), round(area.height)
        scale = self.scale
        dst = (
            round(position.x * scale),
            round(position.y * scale),
            max(1, round(display_size.width * scale)),
            max(1, round(display_size.height * scale)),
        )
        self._apply_clip()
        gpu.blit_texture(
            self.surface,
            surface.texture,
            dst,
            (sx, sy, sw, sh),
            src_size,
            alpha=alpha * factor * (surface._alpha / 255.0),
            flip_h=flip_h,
            flip_v=flip_v,
        )
        self._apply_clip()

    def fill(self, color: Color | None = None) -> None:
        gpu.clear(self.surface, color.rgba if color else (0, 0, 0, 255))
        self._apply_clip()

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
        scale = self.scale
        x, y = rect.x * scale, rect.y * scale
        w, h = rect.width * scale, rect.height * scale
        radius_px = radius * scale
        width_px = width * scale
        border_px = border_width * scale
        self._apply_clip()
        if color.a > 0:
            gpu.draw_rounded_rect(
                self.surface,
                x,
                y,
                w,
                h,
                radius_px,
                width_px,
                (color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0),
            )
        if border_color is not None and border_color.a > 0 and border_px > 0:
            gpu.draw_rounded_rect(
                self.surface,
                x,
                y,
                w,
                h,
                radius_px,
                border_px,
                (
                    border_color.r / 255.0,
                    border_color.g / 255.0,
                    border_color.b / 255.0,
                    border_color.a / 255.0,
                ),
            )
        self._apply_clip()

    def polygon(self, points: Sequence[Vec2], color: Color) -> None:
        if len(points) < 3 or color.a <= 0:
            return
        scale = self.scale
        r, g, b, a = color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0
        pts = [(p.x * scale, p.y * scale) for p in points]
        triangles = []
        x0, y0 = pts[0]
        for i in range(1, len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            triangles.append(
                (x0, y0, r, g, b, a, x1, y1, r, g, b, a, x2, y2, r, g, b, a)
            )
        self._apply_clip()
        gpu.draw_triangles(self.surface, triangles)
        self._apply_clip()

    def line(self, start: Vec2, end: Vec2, color: Color, width: int = 1) -> None:
        if color.a <= 0:
            return
        scale = self.scale
        x0, y0 = start.x * scale, start.y * scale
        x1, y1 = end.x * scale, end.y * scale
        w = max(1.0, width * scale)
        dx, dy = x1 - x0, y1 - y0
        length = (dx * dx + dy * dy) ** 0.5
        if length == 0:
            return
        nx, ny = -dy / length * w / 2.0, dx / length * w / 2.0
        r, g, b, a = color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0
        p = [
            (x0 + nx, y0 + ny),
            (x0 - nx, y0 - ny),
            (x1 - nx, y1 - ny),
            (x1 + nx, y1 + ny),
        ]
        self._apply_clip()
        gpu.draw_triangles(
            self.surface,
            [
                (*p[0], r, g, b, a, *p[1], r, g, b, a, *p[2], r, g, b, a),
                (*p[0], r, g, b, a, *p[2], r, g, b, a, *p[3], r, g, b, a),
            ],
        )
        self._apply_clip()

    def circle(self, center: Vec2, radius: float, color: Color, width: int = 0) -> None:
        if radius <= 0 or color.a <= 0:
            return
        scale = self.scale
        self._apply_clip()
        gpu.draw_circle(
            self.surface,
            center.x * scale,
            center.y * scale,
            radius * scale,
            width * scale,
            (color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0),
        )
        self._apply_clip()

    @contextmanager
    def clip(self, rect: Rect | None) -> Generator[None]:
        previous = self._clip
        if rect is not None:
            self._clip = (rect.x, rect.y, rect.width, rect.height)
        else:
            self._clip = None
        self._apply_clip()
        try:
            yield
        finally:
            self._clip = previous
            self._apply_clip()


def blur_surface(surface: Surface, radius: float = 10.0) -> Surface:
    """Gaussian blur of ``surface`` (GPU two-pass separable shader)."""
    return gpu.blur_surface(surface, radius)


# ---------------------------------------------------------------------------
# Fonts and text
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _font_index() -> dict[str, dict[str, str]]:
    """Map lower-case family names to style -> font file path."""
    index: dict[str, dict[str, str]] = {}
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts",
            )
        except OSError:
            return index
        fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        i = 0
        while True:
            try:
                display_name, filename, _ = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            path = (
                filename
                if os.path.isabs(filename)
                else os.path.join(fonts_dir, filename)
            )
            name = display_name
            for suffix in (" (TrueType)", " (OpenType)", " (All res)"):
                name = name.removesuffix(suffix)
            first = name.split(" & ")[0].strip()
            lower = first.casefold()
            style = "regular"
            for label, key_name in (
                ("bold italic", "bolditalic"),
                ("bold", "bold"),
                ("italic", "italic"),
            ):
                if lower.endswith(" " + label):
                    lower = lower[: -len(label) - 1].strip()
                    style = key_name
                    break
            index.setdefault(lower, {}).setdefault(style, path)
    return index


@lru_cache(maxsize=64)
def _font_file(family: str, bold: bool, italic: bool) -> str | None:
    if family and os.path.isfile(family):
        return family
    wanted = (
        "bolditalic"
        if bold and italic
        else "bold"
        if bold
        else "italic"
        if italic
        else "regular"
    )
    index = _font_index()
    styles = index.get(family.casefold()) if family else None
    if styles:
        for candidate in (wanted, "bold" if bold else "", "italic" if italic else "", "regular"):
            if candidate and candidate in styles:
                return styles[candidate]
    for fallback in ("arial", "segoe ui", "dejavu sans"):
        styles = index.get(fallback)
        if styles and "regular" in styles:
            return styles["regular"]
    return None


@lru_cache(maxsize=512)
def _pil_font(
    family: str, size: int, bold: bool, italic: bool
) -> ImageFont.FreeTypeFont:
    path = _font_file(family, bold, italic)
    if path is not None:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    if family:
        try:
            return ImageFont.truetype(family, size)
        except OSError:
            pass
    return cast(ImageFont.FreeTypeFont, ImageFont.load_default(size))


@lru_cache(maxsize=4096)
def _render_text(text: str, style: TextConfig, scale: float = 1.0) -> Surface:
    pixel_size = max(1, round(style.size * scale))
    font = _pil_font(style.font, pixel_size, style.bold, style.italic)
    width = max(1, round(font.getlength(text))) if text else 1
    ascent, descent = font.getmetrics()
    height = max(1, ascent + descent)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    color = style.color
    draw.text((0, 0), text, font=font, fill=(color.r, color.g, color.b, color.a))
    return gpu.surface_from_pil(image)


def _text_width(text: str, style: TextConfig) -> int:
    font = _pil_font(style.font, max(1, int(style.size)), style.bold, style.italic)
    return round(font.getlength(text))


def _line_height(style: TextConfig) -> int:
    font = _pil_font(style.font, max(1, int(style.size)), style.bold, style.italic)
    ascent, descent = font.getmetrics()
    return max(1, ascent + descent)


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
    drawing: Drawing | None = None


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

    runs: tuple[_Run, ...]

    def __init__(
        self,
        content: str | Drawing | Text,
        style: TextConfig | None = None,
    ) -> None:
        runs: tuple[_Run, ...]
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
        return hash(self.runs)

    def __radd__(self, other: str) -> Text:
        return Text(other) + self

    @property
    def plain_text(self) -> str:
        return "".join(
            r.content if isinstance(r.content, str) else "" for r in self.runs
        )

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
        surface = Surface(
            (max(1, round(layout.size.width)), max(1, round(layout.size.height)))
        )
        gpu.clear(surface, (0, 0, 0, 0))
        canvas = Canvas(surface)
        for glyph in layout.glyphs:
            if glyph.is_drawing and glyph.drawing is not None:
                glyph.drawing.blit(canvas, Vec2(round(glyph.x), round(glyph.y)))
            else:
                canvas._blit_px(
                    glyph.surface, (round(glyph.x), round(glyph.y)), alpha=1.0, area=None
                )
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
            gx, gy = position.x + glyph.x, position.y + glyph.y
            if glyph.is_drawing and glyph.drawing is not None:
                if reveal is not None:
                    if remaining <= 0:
                        break
                    remaining -= 1
                glyph.drawing.blit(canvas, Vec2(round(gx), round(gy)), alpha=alpha)
                continue
            if glyph.text is None or glyph.style is None:
                continue
            px = round(gx * scale) if scale != 1.0 else round(gx)
            py = round(gy * scale) if scale != 1.0 else round(gy)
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
                    surface = _render_text(prefix, glyph.style, scale)
                    canvas._blit_px(surface, (px, py), alpha=alpha, area=None)
                remaining = 0
                break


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
        cursor_x += surface.width
        line_height = max(line_height, surface.height)
        line_spacing = max(line_spacing, style.line_spacing)

    def add_drawing(drawing: Drawing) -> None:
        nonlocal cursor_x, line_height
        current.append(
            _Glyph(
                surface=drawing.surface,
                x=cursor_x,
                is_drawing=True,
                line_spacing=default_style.line_spacing,
                drawing=drawing,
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
        for token in _tokens(run.content):
            if token == "\n":
                finish_line()
                continue
            if token == " ":
                if not current:
                    continue
                space_width = _text_width(" ", style)
                if max_width and cursor_x + space_width > max_width:
                    finish_line()
                    continue
                add_string(" ", style)
                continue
            token_width = _text_width(token, style)
            if max_width and current and cursor_x + token_width > max_width:
                finish_line()
            if max_width and token_width > max_width:
                for char in token:
                    char_width = _text_width(char, style)
                    if current and cursor_x + char_width > max_width:
                        finish_line()
                    add_string(char, style)
            else:
                add_string(token, style)
    finish_line()

    placed: list[_Glyph] = []
    y_cursor = 0.0
    total_width = 0.0
    fallback_height = _line_height(default_style)
    for glyphs, width, height, spacing in lines:
        height = height or fallback_height
        for glyph in glyphs:
            glyph.y = y_cursor + height - glyph.surface.height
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
    """RPG Maker style sheet: 3 columns x 4 rows per character."""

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
        self._frames: dict[int, tuple[Drawing, ...]] = {}

    @property
    def frame_duration(self) -> float:
        if self._frame_duration is not None:
            return self._frame_duration
        from nextrpg.config import CharacterConfig

        return CharacterConfig().frame_duration

    def frames(self, direction: Direction) -> tuple[Drawing, ...]:
        row = direction.row
        if row not in self._frames:
            self._frames[row] = self._build_frames(row)
        return self._frames[row]

    def _build_frames(self, row: int) -> tuple[Drawing, ...]:
        cell_w = self.sheet.width / 3
        cell_h = self.sheet.height / 4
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
