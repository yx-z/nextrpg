"""Small immutable geometry value types used across nextrpg.

The public surface is intentionally tiny: :class:`Vec2`, :class:`Size`,
:class:`Rect`, :class:`Anchor`, :class:`Direction` and :class:`Padding`.
All units are pixels; angles/velocities are expressed per second.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import atan2, hypot, pi, sqrt
from typing import NamedTuple

type Number = int | float


class Vec2(NamedTuple):
    """A 2D point / vector. ``Coordinate`` is kept as an alias."""

    x: float = 0.0
    y: float = 0.0

    def __add__(self, other: Vec2 | Size) -> Vec2:  # type: ignore[override]
        if isinstance(other, Size):
            return Vec2(self.x + other.width, self.y + other.height)
        return Vec2(self.x + other.x, self.y + other.y)

    def __sub__(self, other: Vec2 | Size) -> Vec2:
        if isinstance(other, Size):
            return Vec2(self.x - other.width, self.y - other.height)
        return Vec2(self.x - other.x, self.y - other.y)

    def __mul__(self, factor: Number) -> Vec2:  # type: ignore[override]
        return Vec2(self.x * factor, self.y * factor)

    def __rmul__(self, factor: Number) -> Vec2:  # type: ignore[override]
        return self * factor

    def __truediv__(self, factor: Number) -> Vec2:
        return Vec2(self.x / factor, self.y / factor)

    def __neg__(self) -> Vec2:
        return Vec2(-self.x, -self.y)

    @property
    def length(self) -> float:
        return hypot(self.x, self.y)

    @property
    def size(self) -> Size:
        return Size(self.x, self.y)

    @property
    def as_int(self) -> tuple[int, int]:
        return (round(self.x), round(self.y))

    def distance_to(self, other: Vec2) -> float:
        return hypot(self.x - other.x, self.y - other.y)

    def moved(self, dx: Number = 0, dy: Number = 0) -> Vec2:
        return Vec2(self.x + dx, self.y + dy)

    def normalized(self) -> Vec2:
        length = self.length
        return Vec2(0.0, 0.0) if length == 0 else Vec2(self.x / length, self.y / length)


Coordinate = Vec2
ORIGIN = Vec2(0, 0)


class Size(NamedTuple):
    width: float = 0.0
    height: float = 0.0

    def __add__(self, other: Size) -> Size:  # type: ignore[override]
        return Size(self.width + other.width, self.height + other.height)

    def __sub__(self, other: Size) -> Size:
        return Size(self.width - other.width, self.height - other.height)

    def __mul__(self, factor: Number) -> Size:  # type: ignore[override]
        return Size(self.width * factor, self.height * factor)

    def __rmul__(self, factor: Number) -> Size:  # type: ignore[override]
        return self * factor

    def __truediv__(self, factor: Number) -> Size:
        return Size(self.width / factor, self.height / factor)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def as_int(self) -> tuple[int, int]:
        return (round(self.width), round(self.height))

    @property
    def center(self) -> Vec2:
        return Vec2(self.width / 2, self.height / 2)

    @property
    def to_vec(self) -> Vec2:
        return Vec2(self.width, self.height)


ZERO_SIZE = Size(0, 0)


class Anchor(Enum):
    """One of the nine anchor points of a rectangle."""

    TOP_LEFT = "top_left"
    TOP = "top"
    TOP_RIGHT = "top_right"
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM = "bottom"
    BOTTOM_RIGHT = "bottom_right"

    @property
    def is_top(self) -> bool:
        return self in (Anchor.TOP_LEFT, Anchor.TOP, Anchor.TOP_RIGHT)

    @property
    def is_bottom(self) -> bool:
        return self in (Anchor.BOTTOM_LEFT, Anchor.BOTTOM, Anchor.BOTTOM_RIGHT)

    @property
    def is_left(self) -> bool:
        return self in (Anchor.TOP_LEFT, Anchor.LEFT, Anchor.BOTTOM_LEFT)

    @property
    def is_right(self) -> bool:
        return self in (Anchor.TOP_RIGHT, Anchor.RIGHT, Anchor.BOTTOM_RIGHT)

    def offset(self, size: Size) -> Vec2:
        """Offset from the anchor point to the top-left of a box of ``size``."""
        fx = 0.0 if self.is_left else (1.0 if self.is_right else 0.5)
        fy = 0.0 if self.is_top else (1.0 if self.is_bottom else 0.5)
        return Vec2(-size.width * fx, -size.height * fy)

    def point_in(self, rect: Rect) -> Vec2:
        fx = 0.0 if self.is_left else (1.0 if self.is_right else 0.5)
        fy = 0.0 if self.is_top else (1.0 if self.is_bottom else 0.5)
        return Vec2(rect.x + rect.width * fx, rect.y + rect.height * fy)


class Rect(NamedTuple):
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0

    # -- edges & points -------------------------------------------------
    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    @property
    def center(self) -> Vec2:
        return Vec2(self.x + self.width / 2, self.y + self.height / 2)

    @property
    def topleft(self) -> Vec2:
        return Vec2(self.x, self.y)

    @property
    def position(self) -> Vec2:
        return Vec2(self.x, self.y)

    @property
    def as_int(self) -> tuple[int, int, int, int]:
        return (round(self.x), round(self.y), round(self.width), round(self.height))

    def point_at(self, anchor: Anchor) -> Vec2:
        return anchor.point_in(self)

    def moved(self, delta: Vec2) -> Rect:
        return Rect(self.x + delta.x, self.y + delta.y, self.width, self.height)

    # -- construction ---------------------------------------------------
    @classmethod
    def from_anchor(cls, anchor: Anchor, point: Vec2, size: Size) -> Rect:
        offset = anchor.offset(size)
        return cls(point.x + offset.x, point.y + offset.y, size.width, size.height)

    @classmethod
    def from_points(cls, a: Vec2, b: Vec2) -> Rect:
        left, top = min(a.x, b.x), min(a.y, b.y)
        return cls(left, top, abs(a.x - b.x), abs(a.y - b.y))

    # -- queries --------------------------------------------------------
    def intersects(self, other: Rect) -> bool:
        return (
            self.x < other.x + other.width
            and other.x < self.x + self.width
            and self.y < other.y + other.height
            and other.y < self.y + self.height
        )

    def contains(self, point: Vec2) -> bool:
        return (
            self.x <= point.x <= self.x + self.width
            and self.y <= point.y <= self.y + self.height
        )

    def contains_rect(self, other: Rect) -> bool:
        return (
            self.x <= other.x
            and self.y <= other.y
            and other.x + other.width <= self.x + self.width
            and other.y + other.height <= self.y + self.height
        )

    def intersection(self, other: Rect) -> Rect | None:
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect(left, top, right - left, bottom - top)

    def expanded(self, dx: float, dy: float | None = None) -> Rect:
        """Grow by ``dx`` horizontally and ``dy`` vertically on both sides."""
        dy = dx if dy is None else dy
        return Rect(self.x - dx, self.y - dy, self.width + 2 * dx, self.height + 2 * dy)

    def clamped_within(self, bounds: Rect) -> Rect:
        x = min(max(self.x, bounds.x), max(bounds.x, bounds.right - self.width))
        y = min(max(self.y, bounds.y), max(bounds.y, bounds.bottom - self.height))
        return Rect(x, y, self.width, self.height)


def place(point: Vec2, anchor: Anchor, size: Size) -> Rect:
    """Return a rect of ``size`` whose ``anchor`` sits at ``point``."""
    return Rect.from_anchor(anchor, point, size)


class Direction(Enum):
    """8-way facing/movement direction (screen coordinates: +y is down).

    Diagonal ``delta`` vectors are normalized so walking diagonally is exactly
    as fast as walking straight. ``row`` maps to the 4-row RPG Maker sprite
    sheet: diagonals use the horizontal row of their left/right component.
    """

    DOWN = (1, 0, 0)
    LEFT = (0, -1, 1)
    RIGHT = (0, 1, 2)
    UP = (-1, 0, 3)
    DOWN_LEFT = (1, -1, 1)
    DOWN_RIGHT = (1, 1, 2)
    UP_LEFT = (-1, -1, 1)
    UP_RIGHT = (-1, 1, 2)

    def __init__(self, dy: int, dx: int, row: int) -> None:
        self._dy = dy
        self._dx = dx
        self._row = row

    @property
    def delta(self) -> Vec2:
        """Unit movement vector; diagonals are normalized to length 1."""
        if self._dx and self._dy:
            inv = sqrt(0.5)
            return Vec2(self._dx * inv, self._dy * inv)
        return Vec2(self._dx, self._dy)

    @property
    def row(self) -> int:
        """Sprite sheet row for this facing (RPG Maker layout)."""
        return self._row

    @property
    def is_horizontal(self) -> bool:
        return self._dx != 0

    @property
    def is_diagonal(self) -> bool:
        return self._dx != 0 and self._dy != 0

    @property
    def opposite(self) -> Direction:
        return {
            Direction.UP: Direction.DOWN,
            Direction.DOWN: Direction.UP,
            Direction.LEFT: Direction.RIGHT,
            Direction.RIGHT: Direction.LEFT,
            Direction.UP_LEFT: Direction.DOWN_RIGHT,
            Direction.DOWN_RIGHT: Direction.UP_LEFT,
            Direction.UP_RIGHT: Direction.DOWN_LEFT,
            Direction.DOWN_LEFT: Direction.UP_RIGHT,
        }[self]

    @classmethod
    def from_delta(cls, dx: float, dy: float) -> Direction | None:
        """Direction matching the signs of ``dx``/``dy`` (None if both 0)."""
        sx = 0 if abs(dx) < 1e-9 else (1 if dx > 0 else -1)
        sy = 0 if abs(dy) < 1e-9 else (1 if dy > 0 else -1)
        return _DELTA_DIRECTIONS.get((sy, sx))

    @classmethod
    def towards(cls, source: Vec2, target: Vec2) -> Direction:
        """Direction (one of 8) facing ``target`` from ``source``."""
        dx, dy = target.x - source.x, target.y - source.y
        if dx == 0 and dy == 0:
            return cls.DOWN
        sector = round(atan2(dy, dx) / (pi / 4)) % 8
        return _DIRECTION_SECTORS[sector]


_DIRECTION_SECTORS = (
    Direction.RIGHT,
    Direction.DOWN_RIGHT,
    Direction.DOWN,
    Direction.DOWN_LEFT,
    Direction.LEFT,
    Direction.UP_LEFT,
    Direction.UP,
    Direction.UP_RIGHT,
)

_DELTA_DIRECTIONS: dict[tuple[int, int], Direction] = {
    (-1, 0): Direction.UP,
    (-1, 1): Direction.UP_RIGHT,
    (-1, -1): Direction.UP_LEFT,
    (0, 1): Direction.RIGHT,
    (0, -1): Direction.LEFT,
    (1, 0): Direction.DOWN,
    (1, 1): Direction.DOWN_RIGHT,
    (1, -1): Direction.DOWN_LEFT,
}


@dataclass(frozen=True, slots=True)
class Padding:
    top: float = 0
    right: float = 0
    bottom: float = 0
    left: float = 0

    @property
    def horizontal(self) -> float:
        return self.left + self.right

    @property
    def vertical(self) -> float:
        return self.top + self.bottom

    @property
    def size(self) -> Size:
        return Size(self.horizontal, self.vertical)


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (min(value, high))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out(t: float) -> float:
    t = clamp(t, 0.0, 1.0)
    return 1.0 - (1.0 - t) ** 3


def point_in_polygon(point: Vec2, polygon: tuple[Vec2, ...] | list[Vec2]) -> bool:
    """Ray-casting point-in-polygon test."""
    inside = False
    count = len(polygon)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        pi, pj = polygon[i], polygon[j]
        if (pi.y > point.y) != (pj.y > point.y):
            x_cross = (pj.x - pi.x) * (point.y - pi.y) / (pj.y - pi.y) + pi.x
            if point.x < x_cross:
                inside = not inside
        j = i
    return inside


def _segments_intersect(a: Vec2, b: Vec2, c: Vec2, d: Vec2) -> bool:
    def orient(p: Vec2, q: Vec2, r: Vec2) -> float:
        return (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)

    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0)


def polygon_intersects_rect(polygon: tuple[Vec2, ...], rect: Rect) -> bool:
    """True when the polygon and rectangle share any area (or touch)."""
    n = len(polygon)
    if n == 0:
        return False
    if n < 3:
        return any(
            rect.intersection(Rect.from_points(polygon[i], polygon[(i + 1) % n]))
            is not None
            for i in range(n)
        )
    corners = (
        Vec2(rect.left, rect.top),
        Vec2(rect.right, rect.top),
        Vec2(rect.right, rect.bottom),
        Vec2(rect.left, rect.bottom),
    )
    if any(point_in_polygon(corner, polygon) for corner in corners):
        return True
    if any(rect.contains(point) for point in polygon):
        return True
    for i in range(n):
        a, b = polygon[i], polygon[(i + 1) % n]
        for j in range(4):
            if _segments_intersect(a, b, corners[j], corners[(j + 1) % 4]):
                return True
    return False
