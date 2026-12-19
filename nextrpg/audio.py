"""Background music and sound effects backed by pyglet.media.

Each :class:`~nextrpg.engine.World` owns an :class:`Audio` service
(``world.audio``). There is no global active audio: scenes call methods on
``world.audio`` directly and :meth:`Sound.play` takes the audio service it
should play through.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from functools import lru_cache
from os import fspath
from pathlib import Path
from typing import Any

import pyglet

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
    """Owns the pyglet media players for one game instance."""

    def __init__(self, config: AudioConfig | None = None) -> None:
        self.config = config or AudioConfig()
        self.available = False
        self._current_music: str | None = None
        self._music_player: Any = None
        self._music_source: Any = None
        self._sound_players: list[Any] = []
        if self.config.enabled:
            with contextlib.suppress(Exception):
                pyglet.media.get_audio_driver()
                self.available = True

    # -- music ----------------------------------------------------------
    def play_music(self, spec: MusicSpec | None) -> None:
        if spec is None:
            self.stop_music()
            return
        if not self.available:
            return
        key = fspath(spec.path)
        if key == self._current_music and self._music_player is not None:
            return
        with contextlib.suppress(Exception):
            self.stop_music()
            source = pyglet.media.load(key)
            player = pyglet.media.Player()
            player.loop = spec.loop
            target_volume = (
                self.config.music_volume if spec.volume is None else spec.volume
            )
            target_volume = max(0.0, min(1.0, target_volume))
            player.volume = target_volume
            player.queue(source)
            player.play()
            self._music_player = player
            self._music_source = source
            self._current_music = key
            if spec.fade_ms > 0:
                self._fade_in(player, target_volume, spec.fade_ms / 1000.0)

    def _fade_in(self, player: Any, target_volume: float, duration: float) -> None:
        steps = 10
        player.volume = 0.0
        state = {"elapsed": 0.0}

        def tick(dt: float) -> None:
            state["elapsed"] += dt
            t = min(1.0, state["elapsed"] / max(duration, 1e-6))
            if self._music_player is player:
                player.volume = target_volume * t
            if t >= 1.0:
                pyglet.clock.unschedule(tick)

        pyglet.clock.schedule_interval(tick, max(duration, 1e-6) / steps)

    def stop_music(self) -> None:
        self._current_music = None
        player = self._music_player
        self._music_player = None
        self._music_source = None
        if player is not None:
            with contextlib.suppress(Exception):
                player.pause()
                player.delete()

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
        with contextlib.suppress(Exception):
            player = pyglet.media.Player()
            player.queue(sound)
            volume = self.config.sound_volume if spec.volume is None else spec.volume
            player.volume = max(0.0, min(1.0, volume))
            player.play()
            self._sound_players = [
                p for p in self._sound_players if p.playing or p.time == 0.0
            ]
            self._sound_players.append(player)


@lru_cache(maxsize=64)
def _load_sound(path: str) -> Any:
    with contextlib.suppress(Exception):
        return pyglet.media.load(path, streaming=False)
    return None


class Sound:
    """A reusable sound effect: ``Sound(SoundSpec(path)).play(world.audio)``."""

    def __init__(self, spec: SoundSpec) -> None:
        self.spec = spec

    def play(self, audio: Audio | None = None) -> None:
        if audio is not None:
            audio.play_sound(self.spec)
