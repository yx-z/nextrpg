"""Scenes, the world runtime, transitions and the debug overlay.

The runtime is mutable: scenes persist across frames and change in place.
Immutable *specs* describe what to build; the build step happens once when a
map is entered, not on every tick.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from nextrpg.audio import Audio
from nextrpg.color import Color
from nextrpg.config import Config
from nextrpg.drawing import Canvas, Text, clear_scaled_cache
from nextrpg.geometry import Rect, Vec2
from nextrpg.gpu import Surface
from nextrpg.input import InputEvent, QuitRequested, is_key

if TYPE_CHECKING:
    from nextrpg.map import MapFactory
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


class Transition(Scene):
    """A full-screen fade overlay that swaps the scene underneath.

    ``world.go(factory)`` pushes a Transition on top of the current scene.
    The overlay fades out, asks ``factory(world)`` for the next scene (or
    ``(scene, state)``), swaps it in beneath itself, then fades back in and
    pops itself. Input is swallowed while the fade runs.
    """

    def __init__(self, factory: SceneFactory, color: Color, duration: float) -> None:
        self.factory = factory
        self.color = color
        self.duration = max(duration, 1e-6)
        self.phase = "out"
        self.elapsed = 0.0

    def handle(self, event: InputEvent, world: World) -> None:
        return None

    def update(self, dt: float, world: World) -> None:
        self.elapsed += dt
        if self.phase == "out" and self.elapsed >= self.duration:
            world._swap_scenes_under_overlay(self.factory)
            self.phase = "in"
            self.elapsed = 0.0
        elif self.phase == "in" and self.elapsed >= self.duration:
            world.pop_scene()

    def draw(self, canvas: Canvas, world: World) -> None:
        underlying = world.scene_below_overlay()
        if underlying is not None:
            underlying.draw(canvas, world)
        t = min(1.0, self.elapsed / self.duration)
        alpha = t if self.phase == "out" else 1.0 - t
        if alpha > 0:
            canvas.rect(
                Rect(0, 0, *canvas.size),
                self.color.with_alpha(round(255 * alpha)),
            )


class World:
    """Owns scenes, state, config, audio and the scene stack for one game."""

    def __init__(
        self,
        *,
        config: Config | None = None,
        state: GameState | None = None,
        screen: Surface | None = None,
        render_scale: float = 1.0,
        audio: Audio | None = None,
        fps: float = 60.0,
        maps: Iterable[MapFactory] = (),
    ) -> None:
        self.config = config or Config()
        if state is None:
            from nextrpg.state import GameState

            state = GameState()
        self.state = state
        self.audio = audio or Audio(self.config.audio)
        self.screen = screen
        # Pixel ratio of ``screen`` relative to the logical design resolution
        # in ``config.window.size`` (1.0 for native resolution; >1 on high-DPI
        # windows so scenes draw with a scaled Canvas).
        self.render_scale = render_scale
        self.running = True
        self.debug_enabled = self.config.debug.enabled
        self.time = 0.0
        self.fps = fps
        self.scenes: list[Scene] = []
        self.map_cache: dict[str, Any] = {}
        # Map factories addressable by ``map_id`` (used when loading saves).
        self.maps: dict[str, MapFactory] = {m.map_id: m for m in maps}
        self.logs: deque[str] = deque(maxlen=max(4, self.config.debug.overlay_lines))

    # -- scenes ---------------------------------------------------------
    @property
    def current_scene(self) -> Scene:
        return self.scenes[-1]

    def scene_below_overlay(self) -> Scene | None:
        """The scene directly under the top overlay (if any)."""
        return self.scenes[-2] if len(self.scenes) >= 2 else None

    def log(self, message: str) -> None:
        self.logs.append(message)
        logger.debug(message)

    def _push(self, scene: Scene) -> None:
        scene.world = self
        self.scenes.append(scene)
        scene.enter(self)

    def push_scene(self, scene: Scene) -> None:
        """Push an overlay scene on top of the current one."""
        self._push(scene)

    def pop_scene(self) -> Scene | None:
        """Remove and return the top scene (the base scene is kept)."""
        if len(self.scenes) <= 1:
            return None
        scene = self.scenes.pop()
        scene.exit()
        return scene

    def set_scene(self, scene: Scene, state: GameState | None = None) -> None:
        """Replace the whole scene stack with ``scene``."""
        while self.scenes:
            self.scenes.pop().exit()
        if state is not None:
            self.state = state
        self._push(scene)

    def clear_map_cache(self) -> None:
        self.map_cache.clear()
        # Scaled background copies can be tens of MB on high-DPI windows.
        clear_scaled_cache()

    def _apply_factory(self, factory: SceneFactory) -> None:
        result = factory(self)
        if isinstance(result, tuple):
            scene, state = result
            self.set_scene(scene, state)
        else:
            self.set_scene(result)

    def _swap_scenes_under_overlay(self, factory: SceneFactory) -> None:
        """Build ``factory(self)`` and put it under the top overlay scene."""
        result = factory(self)
        scene, state = result if isinstance(result, tuple) else (result, None)
        overlay = self.scenes[-1] if self.scenes else None
        while self.scenes:
            removed = self.scenes.pop()
            if removed is not overlay:
                removed.exit()
        if state is not None:
            self.state = state
        if overlay is not None:
            self.scenes.append(overlay)
        scene.world = self
        self.scenes.insert(0, scene)
        scene.enter(self)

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
        color = self.config.transition.color or self.config.window.background
        self.push_scene(Transition(factory, color, duration))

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
        if self.scenes:
            self.current_scene.handle(event, self)

    def update(self, dt: float) -> None:
        self.time += dt
        if self.scenes:
            self.current_scene.update(dt, self)

    def render(self, canvas: Canvas | None = None) -> None:
        if canvas is None:
            if self.screen is None:
                raise RuntimeError("World has no screen; pass a Canvas to render().")
            logical = (
                self.config.window.size if self.render_scale != 1.0 else None
            )
            canvas = Canvas(
                self.screen, scale=self.render_scale, logical_size=logical
            )
        canvas.fill(self.config.window.background)
        if self.scenes:
            self.current_scene.draw(canvas, self)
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
