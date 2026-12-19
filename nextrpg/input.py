"""Input events handed to scenes and UI widgets.

Scenes never touch raw window-system event objects; the game loop converts them into
these small immutable values first, which makes scenes trivial to drive from
tests or replays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from nextrpg.config import KeyCodes
from nextrpg.geometry import Size, Vec2


@dataclass(frozen=True, slots=True)
class InputEvent:
    """Base class for all input events."""

    __match_args__: ClassVar[tuple[str, ...]] = ()


@dataclass(frozen=True, slots=True)
class KeyDown(InputEvent):
    key: int
    repeat: bool = False


@dataclass(frozen=True, slots=True)
class KeyUp(InputEvent):
    key: int


@dataclass(frozen=True, slots=True)
class MouseDown(InputEvent):
    pos: Vec2
    button: int = 1


@dataclass(frozen=True, slots=True)
class MouseMove(InputEvent):
    pos: Vec2


@dataclass(frozen=True, slots=True)
class WindowResized(InputEvent):
    size: Size


@dataclass(frozen=True, slots=True)
class QuitRequested(InputEvent):
    pass


def is_key(event: InputEvent, keys: KeyCodes) -> bool:
    """True when ``event`` is a key press matching ``keys`` (one or many)."""
    if not isinstance(event, KeyDown) or event.repeat:
        return False
    if isinstance(keys, (tuple, list, set, frozenset)):
        return event.key in keys
    return event.key == keys
