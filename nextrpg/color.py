"""RGBA colour value with small blending/rendering helpers."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Self


@dataclass(frozen=True, slots=True)
class Color:
    r: int
    g: int
    b: int
    a: int = 255

    def __post_init__(self) -> None:
        for name in ("r", "g", "b", "a"):
            value = getattr(self, name)
            if not 0 <= value <= 255:
                raise ValueError(f"Color channel {name}={value} must be in 0..255.")

    def with_alpha(self, alpha: int) -> Self:
        return type(self)(self.r, self.g, self.b, alpha)

    def scale_alpha(self, factor: float) -> Self:
        return self.with_alpha(round(max(0.0, min(1.0, factor)) * 255))

    def mix(self, other: Color, t: float) -> Color:
        t = max(0.0, min(1.0, t))
        return Color(
            round(self.r + (other.r - self.r) * t),
            round(self.g + (other.g - self.g) * t),
            round(self.b + (other.b - self.b) * t),
            round(self.a + (other.a - self.a) * t),
        )

    @property
    def rgb(self) -> tuple[int, int, int]:
        return (self.r, self.g, self.b)

    @property
    def rgba(self) -> tuple[int, int, int, int]:
        return (self.r, self.g, self.b, self.a)

    def __iter__(self) -> Iterator[int]:
        yield from self.rgba

    @classmethod
    def from_hex(cls, value: str, alpha: int) -> Self:
        text = value.lstrip("#")
        if len(text) == 6:
            return cls(int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), alpha)
        if len(text) == 8:
            return cls(
                int(text[0:2], 16),
                int(text[2:4], 16),
                int(text[4:6], 16),
                int(text[6:8], 16),
            )
        raise ValueError(f"Expected #rrggbb or #rrggbbaa, got {value!r}.")


BLACK: Final = Color(0, 0, 0)
WHITE: Final = Color(255, 255, 255)
RED: Final = Color(255, 0, 0)
GREEN: Final = Color(0, 255, 0)
BLUE: Final = Color(0, 0, 255)
TRANSPARENT: Final = Color(0, 0, 0, 0)
