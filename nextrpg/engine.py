"""Scenes, the world runtime, transitions and the debug overlay.

The runtime is mutable: scenes persist across frames and change in place.
Immutable *specs* describe what to build; the build step happens once when a
map is entered, not on every tick.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pygame

from nextrpg.audio import Audio
from nextrpg.config import Config, using_config
from nextrpg.drawing import Canvas, Text
from nextrpg.geometry import Rect, Vec2
from nextrpg.input import InputEvent, QuitRequested, is_key

if TYPE_CHECKING:
    from nextrpg.state import GameState

type SceneResult = "Scene | tuple[Scene, GameState]"
type SceneFactory = Callable[["World"], SceneResult]

logger = logging.getLogger("nextrpg")


class Scene:
    """Base class for everything that can be shown by the :class:`World`."""

    world: World

    def enter(self, world: World) -> None:
        """Called when the scene becomes active."""

    def exit(self) -> None:
        """Called when the scene is removed or replaced."""

    def update(self, dt: float, world: World) -> None:
        """Advance the scene by ``dt`` seconds."""

    def handle(self, event: InputEvent, world: World) -> None:
        """Handle one input event."""

    def draw(self, canvas: Canvas, world: World) -> None:
        """Draw the scene onto ``canvas``."""


class _Transition:
    def __init__(self, factory: SceneFactory, duration: float) -> None:
        self.factory = factory
        self.duration = max(duration, 1e-6)
        self.phase = "out"
        self.elapsed = 0.0

    def update(self, dt: float, world: World) -> None:
        self.elapsed += dt
        if self.phase == "out" and self.elapsed >= self.duration:
            world._apply_factory(self.factory)
            self.phase = "in"
            self.elapsed = 0.0
        elif self.phase == "in" and self.elapsed >= self.duration:
            world._transition = None

    def draw(self, canvas: Canvas, world: World) -> None:
        color = world.config.transition.color or world.config.window.background
        t = min(1.0, self.elapsed / self.duration)
        alpha = t if self.phase == "out" else 1.0 - t
        if alpha > 0:
            canvas.rect(Rect(0, 0, *canvas.size), color.with_alpha(round(255 * alpha)))


class World:
    """Owns scenes, state, config, audio and the scene stack for one game."""

    def __init__(
        self,
        *,
        config: Config | None = None,
        state: GameState | None = None,
        screen: pygame.Surface | None = None,
        audio: Audio | None = None,
        fps: float = 60.0,
    ) -> None:
        self.config = config or Config()
        if state is None:
            from nextrpg.state import GameState

            state = GameState()
        self.state = state
        self.audio = audio or Audio(self.config.audio)
        self.screen = screen
        self.running = True
        self.debug_enabled = self.config.debug.enabled
        self.time = 0.0
        self.fps = fps
        self.scenes: list[Scene] = []
        self.map_cache: dict[str, Any] = {}
        self.logs: deque[str] = deque(maxlen=max(4, self.config.debug.overlay_lines))
        self._transition: _Transition | None = None

    # -- scope ----------------------------------------------------------
    @contextmanager
    def _scope(self) -> Generator[None, None, None]:
        token = self.audio.activate()
        try:
            with using_config(self.config):
                yield
        finally:
            Audio.deactivate(token)

    # -- scenes ---------------------------------------------------------
    @property
    def current_scene(self) -> Scene:
        return self.scenes[-1]

    def log(self, message: str) -> None:
        self.logs.append(message)
        logger.debug(message)

    def _push(self, scene: Scene) -> None:
        scene.world = self
        self.scenes.append(scene)
        scene.enter(self)

    def push_scene(self, scene: Scene) -> None:
        """Push an overlay scene on top of the current one."""
        with self._scope():
            self._push(scene)

    def pop_scene(self) -> Scene | None:
        """Remove and return the top scene (the base scene is kept)."""
        with self._scope():
            if len(self.scenes) <= 1:
                return None
            scene = self.scenes.pop()
            scene.exit()
            return scene

    def set_scene(self, scene: Scene, state: GameState | None = None) -> None:
        """Replace the whole scene stack with ``scene``."""
        with self._scope():
            while self.scenes:
                self.scenes.pop().exit()
            if state is not None:
                self.state = state
            self._push(scene)

    def clear_map_cache(self) -> None:
        self.map_cache.clear()

    def _apply_factory(self, factory: SceneFactory) -> None:
        result = factory(self)
        if isinstance(result, tuple):
            scene, state = result
            self.set_scene(scene, state)
        else:
            self.set_scene(result)

    def go(self, factory: SceneFactory, *, keep_maps: bool = False) -> None:
        """Fade out, build the next scene with ``factory(world)``, fade in.

        The factory may return a scene or a ``(scene, state)`` pair (used when
        loading a save). Map cache is cleared unless ``keep_maps=True`` (set by
        in-game map transitions so revisited maps keep their NPC state).
        """
        if not keep_maps:
            self.clear_map_cache()
        duration = self.config.transition.fade_duration
        if duration <= 0:
            self._apply_factory(factory)
            return
        self._transition = _Transition(factory, duration)

    def quit(self) -> None:
        self.running = False

    # -- frame ----------------------------------------------------------
    def dispatch(self, event: InputEvent) -> None:
        if isinstance(event, QuitRequested):
            self.quit()
            return
        if is_key(event, self.config.keys.debug_toggle):
            self.debug_enabled = not self.debug_enabled
            return
        with self._scope():
            if self._transition is not None:
                return
            if self.scenes:
                self.current_scene.handle(event, self)

    def update(self, dt: float) -> None:
        self.time += dt
        with self._scope():
            if self._transition is not None:
                self._transition.update(dt, self)
                return
            if self.scenes:
                self.current_scene.update(dt, self)

    def render(self, canvas: Canvas | None = None) -> None:
        if canvas is None:
            if self.screen is None:
                raise RuntimeError("World has no screen; pass a Canvas to render().")
            canvas = Canvas(self.screen)
        with self._scope():
            canvas.fill(self.config.window.background)
            if self.scenes:
                self.current_scene.draw(canvas, self)
            if self._transition is not None:
                self._transition.draw(canvas, self)
            if self.debug_enabled:
                draw_debug_overlay(canvas, self)

    def tick(
        self, dt: float = 1.0 / 60.0, events: Iterable[InputEvent] = ()
    ) -> None:
        """Convenience for tests and headless drivers: events, update, render."""
        for event in events:
            self.dispatch(event)
        self.update(dt)
        if self.screen is not None or self.scenes:
            self.render()


def draw_debug_overlay(canvas: Canvas, world: World) -> None:
    cfg = world.config.debug
    if not cfg.overlay:
        return
    scene_name = type(world.current_scene).__name__ if world.scenes else "-"
    lines = [f"FPS {world.fps:.0f}  scene {scene_name}  t={world.time:.1f}s"]
    lines.extend(world.logs)
    lines = lines[-cfg.overlay_lines :]
    style = (
        world.config.text.with_size(cfg.overlay_font_size)
        .with_wrap(None)
        .with_line_spacing(2)
    )
    text = Text("\n".join(lines), style)
    size = text.size()
    rect = Rect(0, 0, size.width + 16, size.height + 12)
    canvas.rect(rect, cfg.overlay_background)
    text.draw(canvas, Vec2(8, 6), default_style=style)
