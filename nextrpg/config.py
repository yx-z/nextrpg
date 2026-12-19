"""Configuration for a nextrpg game.

Everything is a plain frozen dataclass. There is no mutable global singleton:
a :class:`Config` is owned by the running :class:`~nextrpg.game.Game` and is
made available to deep helpers through a :class:`~contextvars.ContextVar`
(``config()``). Use :func:`using_config` to run a block against another
config — two games in the same process never interfere.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Self

import pygame as _pygame

from nextrpg.color import BLACK, BLUE, WHITE, Color
from nextrpg.geometry import Size
from nextrpg.items import ItemConfig

type KeyCode = int
type KeyCodes = KeyCode | tuple[KeyCode, ...]


@dataclass(frozen=True, slots=True)
class WindowConfig:
    title: str = "nextrpg"
    size: Size = Size(1280, 720)
    background: Color = BLACK
    fullscreen: bool = False
    resizable: bool = True
    fps: int = 60
    icon: Path | str | None = None
    show_fps_in_title: bool = False


@dataclass(frozen=True, slots=True)
class KeyConfig:
    left: KeyCodes = (_pygame.K_LEFT, _pygame.K_a)
    right: KeyCodes = (_pygame.K_RIGHT, _pygame.K_d)
    up: KeyCodes = (_pygame.K_UP, _pygame.K_w)
    down: KeyCodes = (_pygame.K_DOWN, _pygame.K_s)
    confirm: KeyCodes = (_pygame.K_RETURN, _pygame.K_SPACE, _pygame.K_z)
    cancel: KeyCodes = (_pygame.K_ESCAPE, _pygame.K_TAB, _pygame.K_x)
    menu: KeyCodes = (_pygame.K_ESCAPE, _pygame.K_x)
    debug_toggle: KeyCodes = _pygame.K_F3
    fullscreen_toggle: KeyCodes = _pygame.K_F1
    fps_toggle: KeyCodes = _pygame.K_F2


@dataclass(frozen=True, slots=True)
class TextConfig:
    font: str = "Arial"
    size: int = 28
    color: Color = WHITE
    bold: bool = False
    italic: bool = False
    line_spacing: int = 8
    wrap: int | None = None

    def with_font(self, font: str) -> Self:
        return replace(self, font=font)

    def with_size(self, size: int) -> Self:
        return replace(self, size=size)

    def with_color(self, color: Color) -> Self:
        return replace(self, color=color)

    def with_wrap(self, wrap: int | None) -> Self:
        return replace(self, wrap=wrap)

    def with_line_spacing(self, line_spacing: int) -> Self:
        return replace(self, line_spacing=line_spacing)


@dataclass(frozen=True)
class SayConfig:
    """Look and timing of the dialogue bubble."""

    background: Color = Color(255, 255, 255, 205)
    border_color: Color | None = Color(255, 255, 255, 235)
    border_width: int = 2
    border_radius: int = 12
    padding: int = 16
    name_gap: int = 4
    avatar_gap: int = 12
    bubble_gap: int = 14
    screen_margin: int = 16
    max_width: int = 700
    fade_duration: float = 0.15
    text_delay: float = 0.015
    text: TextConfig | None = None
    name_text: TextConfig | None = None

    @property
    def text_style(self) -> TextConfig:
        return self.text or config().text.with_color(BLACK)

    @property
    def name_style(self) -> TextConfig:
        return self.name_text or self.text_style.with_color(BLUE)


@dataclass(frozen=True, slots=True)
class CutsceneConfig:
    bars_ratio: float = 0.1
    bar_color: Color | None = None
    duration: float = 0.35
    wait: bool = True


@dataclass(frozen=True, slots=True)
class CharacterConfig:
    move_speed: float = 200.0
    frame_duration: float = 0.1
    bounding_width_ratio: float = 0.5
    bounding_height_ratio: float = 0.35
    interact_width_ratio: float = 1.4
    interact_height_ratio: float = 1.4


@dataclass(frozen=True, slots=True)
class MapConfig:
    background_layer: str = "background"
    foreground_layer: str = "foreground"
    above_layer: str = "above_character"
    collision_layer: str = "collision"


@dataclass(frozen=True, slots=True)
class MenuConfig:
    build: Callable[[], PanelSpecLike]
    tmx: Path | str
    dim: Color = Color(0, 0, 0, 120)
    blur: bool = True
    enter_duration: float = 0.2


@dataclass(frozen=True, slots=True)
class TransitionConfig:
    fade_duration: float = 0.25
    color: Color | None = None


@dataclass(frozen=True, slots=True)
class AudioConfig:
    enabled: bool = True
    music_volume: float = 0.8
    sound_volume: float = 1.0


@dataclass(frozen=True, slots=True)
class SaveConfig:
    directory: Path = Path.home() / ".nextrpg"


@dataclass(frozen=True, slots=True)
class DebugConfig:
    enabled: bool = False
    overlay: bool = True
    overlay_background: Color = Color(0, 0, 0, 170)
    overlay_font_size: int = 16
    overlay_lines: int = 10
    collision_color: Color = Color(0, 220, 0, 70)
    interact_color: Color = Color(255, 40, 40, 50)
    move_color: Color = Color(0, 120, 255, 70)
    trigger_color: Color = Color(160, 90, 255, 70)


@dataclass(frozen=True, slots=True)
class RpgConfig:
    item: ItemConfig = field(default_factory=ItemConfig)


@dataclass(frozen=True, slots=True)
class Config:
    window: WindowConfig = field(default_factory=WindowConfig)
    keys: KeyConfig = field(default_factory=KeyConfig)
    text: TextConfig = field(default_factory=TextConfig)
    say: SayConfig = field(default_factory=SayConfig)
    cutscene: CutsceneConfig = field(default_factory=CutsceneConfig)
    character: CharacterConfig = field(default_factory=CharacterConfig)
    map: MapConfig = field(default_factory=MapConfig)
    transition: TransitionConfig = field(default_factory=TransitionConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    save: SaveConfig = field(default_factory=SaveConfig)
    debug: DebugConfig = field(default_factory=DebugConfig)
    rpg: RpgConfig = field(default_factory=RpgConfig)
    menu: MenuConfig | None = None


_current_config: ContextVar[Config | None] = ContextVar("nextrpg_config", default=None)
_default_config: Config | None = None


def config() -> Config:
    """Return the active config for the current execution context."""
    global _default_config
    if (current := _current_config.get()) is not None:
        return current
    if _default_config is None:
        _default_config = Config()
    return _default_config


@contextmanager
def using_config(cfg: Config) -> Generator[Config, None, None]:
    """Make ``cfg`` active for the duration of the ``with`` block."""
    token = _current_config.set(cfg)
    try:
        yield cfg
    finally:
        _current_config.reset(token)


# Referenced by MenuConfig without importing the widget module at runtime
# (widgets import config, so a static import here would be circular).
type PanelSpecLike = object
