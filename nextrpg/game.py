"""The :class:`Game` facade: window, event conversion and the frame loop.

Everything interesting lives in :class:`~nextrpg.engine.World`; ``Game`` only
owns the operating-system window and translates pygame events into
:mod:`nextrpg.input` values. That keeps the runtime drivable from tests
(``world.tick``) and from a browser (``await game.start_web()``) without
special cases.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import sys
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

import pygame

from nextrpg.audio import Audio
from nextrpg.config import Config, WindowConfig
from nextrpg.drawing import load_surface
from nextrpg.engine import Scene, World
from nextrpg.geometry import Size, Vec2
from nextrpg.input import (
    InputEvent,
    KeyDown,
    KeyUp,
    MouseDown,
    MouseMove,
    QuitRequested,
    WindowResized,
    is_key,
)
from nextrpg.state import GameState

type EntryScene = Scene | Callable[..., Scene]

_WINDOW_RESIZED = getattr(pygame, "WINDOWRESIZED", None)
_VIDEO_RESIZE = getattr(pygame, "VIDEORESIZE", None)


def _accepts_world(fn: Callable[..., Any]) -> bool:
    """True when ``fn`` requires a positional argument (the world)."""
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            if parameter.default is inspect.Parameter.empty:
                return True
        elif parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            return False
    return False


def _win_user32() -> Any:
    """``ctypes.windll.user32`` on Windows, or None elsewhere/if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
    except ImportError:
        return None
    return getattr(ctypes.windll, "user32", None)


def _enable_dpi_awareness() -> None:
    """Become per-monitor DPI aware on Windows before opening a window.

    Without this Windows bitmap-stretches the whole framebuffer on scaled
    displays (e.g. 150%/300%), blurring all text no matter how cleanly it was
    rendered. Must run before ``pygame.display.init()``.
    """
    if os.environ.get("SDL_VIDEODRIVER", "").lower() in ("dummy", "offscreen"):
        return
    user32 = _win_user32()
    if user32 is None:
        return
    import ctypes

    shcore = getattr(getattr(ctypes.windll, "shcore", None), "SetProcessDpiAwareness", None)
    with contextlib.suppress(OSError, AttributeError):
        if shcore is not None:
            shcore(2)
            return
        user32.SetProcessDPIAware()


def _system_dpi_scale() -> float:
    """OS UI scaling factor (1.0 at 100%, 3.0 at 300%)."""
    user32 = _win_user32()
    if user32 is None:
        return 1.0
    with contextlib.suppress(AttributeError, OSError):
        get_dpi = getattr(user32, "GetDpiForSystem", None)
        if get_dpi is not None:
            dpi = int(get_dpi())
            if dpi > 0:
                return max(1.0, dpi / 96.0)
    return 1.0


def _work_area() -> tuple[int, int] | None:
    user32 = _win_user32()
    if user32 is None:
        return None
    import ctypes
    from ctypes import wintypes

    with contextlib.suppress(AttributeError, OSError):
        rect = wintypes.RECT()
        ok = user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if ok and width > 0 and height > 0:
            return width, height
    return None


def _initial_window_size(logical: Size) -> tuple[int, int]:
    """Pixel size for the initial window on the current display.

    At 100% scaling this is the logical size. On high-DPI displays the window
    is grown by the OS scale factor, clamped to the desktop work area, so the
    game is comfortably sized while drawing at native pixels.
    """
    lw, lh = max(1, round(logical.width)), max(1, round(logical.height))
    if pygame.display.get_driver() in ("dummy", "offscreen"):
        return lw, lh
    dpi_scale = _system_dpi_scale()
    area = _work_area()
    if area is None:
        info = pygame.display.Info()
        if info.current_w > 0 and info.current_h > 0:
            area = (info.current_w, info.current_h)
    if area is None:
        return round(lw * dpi_scale), round(lh * dpi_scale)
    width, height = area
    scale = min(dpi_scale, (width * 0.96) / lw, (height * 0.94) / lh)
    scale = max(scale, 0.25)
    if abs(scale - 1.0) < 0.02:
        scale = 1.0
    return max(1, round(lw * scale)), max(1, round(lh * scale))


class Game:
    """Owns a window and runs a :class:`World` at a fixed frame rate.

    ``entry_scene`` is either a :class:`Scene` or a callable returning one
    (called with the world if it takes a parameter, otherwise with no
    arguments).

    The game always renders at the logical size in ``config.window.size``.
    Resizing the window (or switching to fullscreen) scales and letterboxes
    that logical frame into the window, so layout and gameplay stay identical
    at any size. Mouse positions are translated back into logical pixels.
    """

    def __init__(
        self,
        entry_scene: EntryScene,
        *,
        config: Config | None = None,
        state: GameState | None = None,
        fps: float | None = None,
        maps: Iterable[Any] = (),
    ) -> None:
        self.entry_scene = entry_scene
        self.config = config or Config()
        self.state = state if state is not None else GameState()
        self.fps = float(fps if fps is not None else self.config.window.fps)
        self.map_factories = tuple(maps)
        self._world: World | None = None
        self._window_surface: pygame.Surface | None = None
        self._screen: pygame.Surface | None = None
        self._logical: pygame.Surface | None = None
        self._scale = 1.0
        self._offset = Vec2(0.0, 0.0)
        self._windowed_size = self.config.window.size.as_int
        self._clock: pygame.time.Clock | None = None
        self._initialized = False
        self._caption_timer = 0.0

    # -- lifecycle ------------------------------------------------------
    @property
    def world(self) -> World:
        self._ensure_initialized()
        assert self._world is not None
        return self._world

    @property
    def screen(self) -> pygame.Surface:
        """The surface the world renders to (window pixels, or the window
        surface itself at native resolution). Logical layout size stays in
        ``config.window.size``."""
        self._ensure_initialized()
        assert self._screen is not None
        return self._screen

    @property
    def window_surface(self) -> pygame.Surface:
        """The actual window surface (differs from ``screen`` when scaled)."""
        self._ensure_initialized()
        assert self._window_surface is not None
        return self._window_surface

    @property
    def scale(self) -> float:
        """Factor mapping logical pixels to window pixels (1.0 at native)."""
        self._ensure_initialized()
        return self._scale

    @property
    def running(self) -> bool:
        return self._world is not None and self._world.running

    def _window_flags(self) -> int:
        window = self.config.window
        flags = 0
        if window.fullscreen:
            flags |= pygame.FULLSCREEN
        elif window.resizable:
            flags |= pygame.RESIZABLE
        return flags

    def _sync_presentation(self) -> None:
        """Fit the logical frame into the current window surface.

        The render target is allocated at the window's pixel resolution (so
        text is rasterized at full native pixels); the logical 1280x720 design
        space is mapped onto it through ``World.render_scale``.
        """
        window_surface = self._window_surface
        if window_surface is None:
            return
        logical = self.config.window.size
        lw, lh = max(1, round(logical.width)), max(1, round(logical.height))
        ww, wh = window_surface.get_size()
        if (ww, wh) == (lw, lh):
            self._scale = 1.0
            self._offset = Vec2(0.0, 0.0)
            self._screen = window_surface
        else:
            scale = min(ww / lw, wh / lh)
            rw = max(1, round(lw * scale))
            rh = max(1, round(lh * scale))
            self._scale = scale
            self._offset = Vec2((ww - rw) / 2.0, (wh - rh) / 2.0)
            if self._logical is None or self._logical.get_size() != (rw, rh):
                self._logical = pygame.Surface((rw, rh)).convert()
            self._screen = self._logical
        if self._world is not None:
            self._world.screen = self._screen
            self._world.render_scale = self._scale

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        _enable_dpi_awareness()
        # Initialize the subsystems we need individually so a missing audio
        # device (headless CI, browsers) does not stop the window from opening;
        # Audio handles the mixer failure on its own.
        pygame.display.init()
        pygame.font.init()
        window = self.config.window
        # Remember the windowed size even when starting in fullscreen so
        # leaving fullscreen restores a sensible window instead of (0, 0).
        self._windowed_size = _initial_window_size(window.size)
        requested = (0, 0) if window.fullscreen else self._windowed_size
        self._window_surface = pygame.display.set_mode(
            requested, self._window_flags()
        )
        self._sync_presentation()
        pygame.display.set_caption(window.title)
        if window.icon is not None:
            try:
                pygame.display.set_icon(load_surface(window.icon))
            except (FileNotFoundError, pygame.error):
                pass
        self._clock = pygame.time.Clock()
        world = World(
            config=self.config,
            state=self.state,
            screen=self._screen,
            render_scale=self._scale,
            audio=Audio(self.config.audio),
            fps=self.fps,
            maps=self.map_factories,
        )
        try:
            scene = self._build_entry(world)
        except Exception:
            # Do not leave a half-initialized window behind when the entry
            # factory fails; a later tick/world access should retry cleanly.
            pygame.quit()
            self._window_surface = None
            self._screen = None
            self._logical = None
            raise
        self._world = world
        self._world.set_scene(scene)
        self._initialized = True

    def toggle_fullscreen(self) -> None:
        """Toggle between windowed and fullscreen at the logical resolution."""
        window = replace(
            self.config.window, fullscreen=not self.config.window.fullscreen
        )
        self._set_window_config(window)
        if not self._initialized:
            return
        if window.fullscreen:
            # Fullscreen uses the desktop size; the logical frame is scaled
            # and letterboxed into it by _sync_presentation.
            self._window_surface = pygame.display.set_mode(
                (0, 0), self._window_flags()
            )
        else:
            self._window_surface = pygame.display.set_mode(
                self._windowed_size, self._window_flags()
            )
        self._sync_presentation()

    def toggle_show_fps(self) -> None:
        """Toggle showing the frame rate in the window title."""
        window = replace(
            self.config.window,
            show_fps_in_title=not self.config.window.show_fps_in_title,
        )
        self._set_window_config(window)
        if self._initialized and not window.show_fps_in_title:
            pygame.display.set_caption(window.title)

    def _set_window_config(self, window: WindowConfig) -> None:
        self.config = replace(self.config, window=window)
        if self._world is not None:
            self._world.config = self.config

    def _build_entry(self, world: World) -> Scene:
        entry = self.entry_scene
        if isinstance(entry, Scene):
            return entry
        if not callable(entry):
            raise TypeError(
                f"entry_scene must be a Scene or a callable, got {entry!r}."
            )
        scene = entry(world) if _accepts_world(entry) else entry()
        if not isinstance(scene, Scene):
            raise TypeError(
                "The entry scene factory must return a Scene (for example "
                f"PanelScene), got {type(scene).__name__}."
            )
        return scene

    def start(self) -> None:
        """Run the blocking desktop loop until the game quits."""
        try:
            while self.tick():
                pass
        finally:
            self.close()

    async def start_web(self) -> None:
        """Run the loop as a coroutine, yielding to the browser event loop."""
        try:
            while self.tick():
                await asyncio.sleep(0)
        finally:
            self.close()

    def close(self) -> None:
        if self._initialized:
            pygame.quit()
            self._initialized = False
            self._window_surface = None
            self._screen = None
            self._logical = None
            self._scale = 1.0
            self._offset = Vec2(0.0, 0.0)
            # Fonts and display-format surfaces cached while running are
            # invalid after pygame.quit(); drop them so the next Game (or a
            # second Game(...).start()) starts from a clean slate.
            from nextrpg import clear_caches

            clear_caches()

    # -- frame ----------------------------------------------------------
    def tick(self, dt: float | None = None) -> bool:
        """Process one frame. Returns False once the game has quit.

        ``dt`` is mostly for tests; when omitted the clock paces the frame at
        ``fps`` and supplies the elapsed time.
        """
        self._ensure_initialized()
        assert self._world is not None and self._clock is not None
        assert self._screen is not None
        if dt is None:
            dt = self._clock.tick(self.fps) / 1000.0
        events = self._poll_events()
        world = self._world
        for event in events:
            world.dispatch(event)
        if not world.running:
            return False
        world.update(dt)
        world.render()
        self._present()
        pygame.display.flip()
        self._update_caption(dt)
        return world.running

    def _present(self) -> None:
        """Blit the already-native render target into the window."""
        window_surface = self._window_surface
        screen = self._screen
        if window_surface is None or screen is None or screen is window_surface:
            return
        if screen.get_size() != window_surface.get_size():
            # Letterbox bars only need filling when the frame is smaller.
            window_surface.fill(self.config.window.background.rgba)
        window_surface.blit(
            screen, (round(self._offset.x), round(self._offset.y))
        )

    def _to_logical(self, pos: tuple[int, int]) -> Vec2:
        if self._screen is self._window_surface and self._scale == 1.0:
            return Vec2(pos[0], pos[1])
        return Vec2(
            (pos[0] - self._offset.x) / self._scale,
            (pos[1] - self._offset.y) / self._scale,
        )

    def _poll_events(self) -> list[InputEvent]:
        result: list[InputEvent] = []
        keys = self.config.keys
        for raw in pygame.event.get():
            kind = raw.type
            if kind == pygame.QUIT:
                result.append(QuitRequested())
            elif kind == pygame.KEYDOWN:
                event = KeyDown(int(raw.key), repeat=bool(getattr(raw, "repeat", False)))
                if is_key(event, keys.fullscreen_toggle):
                    self.toggle_fullscreen()
                elif is_key(event, keys.fps_toggle):
                    self.toggle_show_fps()
                else:
                    result.append(event)
            elif kind == pygame.KEYUP:
                result.append(KeyUp(int(raw.key)))
            elif kind == pygame.MOUSEBUTTONDOWN:
                result.append(
                    MouseDown(self._to_logical(raw.pos), int(raw.button))
                )
            elif kind == pygame.MOUSEMOTION:
                result.append(MouseMove(self._to_logical(raw.pos)))
            elif _VIDEO_RESIZE is not None and kind == _VIDEO_RESIZE:
                result.append(self._on_resize((raw.w, raw.h)))
            elif (
                _WINDOW_RESIZED is not None
                and kind == _WINDOW_RESIZED
                and _WINDOW_RESIZED != _VIDEO_RESIZE
            ):
                result.append(self._on_resize((raw.x, raw.y)))
        return result

    def _on_resize(self, size: tuple[int, int]) -> InputEvent:
        width = max(1, int(size[0]))
        height = max(1, int(size[1]))
        window_surface = self._window_surface
        if window_surface is not None and window_surface.get_size() != (
            width,
            height,
        ):
            self._window_surface = pygame.display.set_mode(
                (width, height), self._window_flags()
            )
        if not self.config.window.fullscreen:
            self._windowed_size = (width, height)
        self._sync_presentation()
        return WindowResized(Size(width, height))

    def _update_caption(self, dt: float) -> None:
        window = self.config.window
        if not window.show_fps_in_title:
            return
        self._caption_timer += dt
        if self._caption_timer < 0.25:
            return
        self._caption_timer = 0.0
        fps = self._clock.get_fps() if self._clock is not None else self.fps
        pygame.display.set_caption(f"{window.title}  {fps:.0f} FPS")
