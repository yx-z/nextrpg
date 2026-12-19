"""Background music and sound effects.

Each :class:`~nextrpg.engine.World` owns an :class:`Audio` service
(``world.audio``). There is no global active audio: scenes call methods on
``world.audio`` directly and :meth:`Sound.play` takes the audio service it
should play through.
"""

from __future__ import annotations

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
    """A reusable sound effect: ``Sound(SoundSpec(path)).play(world.audio)``."""

    def __init__(self, spec: SoundSpec) -> None:
        self.spec = spec

    def play(self, audio: Audio | None = None) -> None:
        if audio is not None:
            audio.play_sound(self.spec)
