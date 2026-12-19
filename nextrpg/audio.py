"""Background music and sound effects.

Each :class:`~nextrpg.game.Game` owns an :class:`Audio` service. Module-level
helpers such as :func:`stop_music` and :meth:`Sound.play` find the active
service through a context variable, so they work from callbacks and story
code without threading the world through every function.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from functools import lru_cache
from os import fspath
from pathlib import Path

import pygame

from nextrpg.config import AudioConfig


@dataclass(frozen=True, slots=True)
class MusicSpec:
    path: Path | str
    loop: bool = True
    volume: float | None = None
    fade_ms: int = 0


@dataclass(frozen=True, slots=True)
class SoundSpec:
    path: Path | str
    volume: float | None = None


class Audio:
    """Owns the pygame mixer for one game instance."""

    def __init__(self, config: AudioConfig | None = None) -> None:
        self.config = config or AudioConfig()
        self.available = False
        self._current_music: str | None = None
        if self.config.enabled:
            try:
                if not pygame.mixer.get_init():
                    pygame.mixer.init()
                self.available = True
                pygame.mixer.music.set_volume(self.config.music_volume)
            except pygame.error:
                self.available = False

    # -- context --------------------------------------------------------
    def activate(self) -> Token[Audio | None]:
        return _current_audio.set(self)

    @staticmethod
    def deactivate(token: Token[Audio | None]) -> None:
        _current_audio.reset(token)

    # -- music ----------------------------------------------------------
    def play_music(self, spec: MusicSpec | None) -> None:
        if spec is None:
            self.stop_music()
            return
        if not self.available:
            return
        key = fspath(spec.path)
        if key == self._current_music and pygame.mixer.music.get_busy():
            return
        try:
            pygame.mixer.music.load(key)
            pygame.mixer.music.set_volume(
                self.config.music_volume if spec.volume is None else spec.volume
            )
            pygame.mixer.music.play(-1 if spec.loop else 0, fade_ms=spec.fade_ms)
            self._current_music = key
        except pygame.error:
            self._current_music = None

    def stop_music(self) -> None:
        self._current_music = None
        if self.available:
            try:
                pygame.mixer.music.stop()
            except pygame.error:
                pass

    @property
    def current_music(self) -> str | None:
        return self._current_music

    # -- sound ----------------------------------------------------------
    def play_sound(self, spec: SoundSpec) -> None:
        if not self.available:
            return
        sound = _load_sound(fspath(spec.path))
        if sound is None:
            return
        volume = self.config.sound_volume if spec.volume is None else spec.volume
        sound.set_volume(max(0.0, min(1.0, volume)))
        sound.play()


@lru_cache(maxsize=64)
def _load_sound(path: str) -> pygame.mixer.Sound | None:
    try:
        return pygame.mixer.Sound(path)
    except (pygame.error, FileNotFoundError):
        return None


class Sound:
    """A reusable sound effect. ``Sound(SoundSpec(path)).play()``."""

    def __init__(self, spec: SoundSpec) -> None:
        self.spec = spec

    def play(self) -> None:
        if (audio := current_audio()) is not None:
            audio.play_sound(self.spec)


_current_audio: ContextVar[Audio | None] = ContextVar(
    "nextrpg_audio", default=None
)


def current_audio() -> Audio | None:
    return _current_audio.get()


def stop_music() -> None:
    if (audio := current_audio()) is not None:
        audio.stop_music()


def play_music(spec: MusicSpec | None) -> None:
    if (audio := current_audio()) is not None:
        audio.play_music(spec)
