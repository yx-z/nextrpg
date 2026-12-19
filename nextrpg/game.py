"""The :class:`Game` facade: window, event conversion and the frame loop.

Everything interesting lives in :class:`~nextrpg.engine.World`; ``Game`` only
owns the operating-system window (a pyglet/OpenGL window), translates native
input into :mod:`nextrpg.input` values and drives the frame loop. Games can
also be driven from tests with ``world.tick`` or ``game.tick``.

Rendering always happens at the logical design resolution in
``config.window.size``. When the window is larger (or fullscreen) the logical
frame is rendered into a native-resolution render target and letterboxed into
the window, so layout stays identical while text and shapes are rasterized at
native pixels.
"""

from __future__ import annotations

import contextlib
import inspect
import os
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

import pyglet
import pyglet.window

from nextrpg import gpu
from nextrpg.audio import Audio
from nextrpg.config import Config, WindowConfig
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
    rendered. Must run before the window is created.
    """
    if os.environ.get("NEXTRPG_HEADLESS") == "1":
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
    if os.environ.get("NEXTRPG_HEADLESS") == "1":
        return lw, lh
    dpi_scale = _system_dpi_scale()
    area = _work_area()
    if area is None:
        return round(lw * dpi_scale), round(lh * dpi_scale)
    width, height = area
    scale = min(dpi_scale, (width * 0.96) / lw, (height * 0.94) / lh)
    scale = max(scale, 0.25)
    if abs(scale - 1.0) < 0.02:
        scale = 1.0
    return max(1, round(lw * scale)), max(1, round(lh * scale))


class Game:
    """Owns a pyglet window and runs a :class:`World` at a fixed frame rate.

    ``entry_scene`` is either a :class:`Scene` or a callable returning one
    (called with the world if it takes a parameter, otherwise with no
    arguments).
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
        self._headless = os.environ.get("NEXTRPG_HEADLESS") == "1"
        self._world: World | None = None
        self._window: Any = None
        self._window_surface: Any = None
        self._screen: Any = None
        self._logical: Any = None
        self._window_size = (max(1, round(self.config.window.size.width)), max(1, round(self.config.window.size.height)))
        self._scale = 1.0
        self._offset = Vec2(0.0, 0.0)
        self._windowed_size = self.config.window.size.as_int
        self._initialized = False
        self._caption = self.config.window.title
        self._caption_timer = 0.0
        self._fps_estimate = self.fps
        self._last_time: float | None = None
        self._events: deque[InputEvent] = deque()

    # -- lifecycle ------------------------------------------------------
    @property
    def world(self) -> World:
        self._ensure_initialized()
        assert self._world is not None
        return self._world

    @property
    def screen(self) -> Any:
        """The surface the world renders to (window pixels, or the window
        surface itself at native resolution). Logical layout size stays in
        ``config.window.size``."""
        self._ensure_initialized()
        return self._screen

    @property
    def window_surface(self) -> Any:
        """The composited window-sized surface (content + letterbox bars)."""
        self._ensure_initialized()
        return self._window_surface

    @property
    def scale(self) -> float:
        """Factor mapping logical pixels to window pixels (1.0 at native)."""
        self._ensure_initialized()
        return self._scale

    @property
    def caption(self) -> str:
        """Current window title."""
        return self._caption

    @property
    def running(self) -> bool:
        return self._world is not None and self._world.running

    def post_event(self, event: InputEvent) -> None:
        """Queue an :mod:`nextrpg.input` event as if it came from the OS."""
        self._events.append(event)

    # -- window callbacks ----------------------------------------------
    def _on_key_press(self, symbol: int, modifiers: int) -> bool:
        self._events.append(KeyDown(int(symbol)))
        return True

    def _on_key_release(self, symbol: int, modifiers: int) -> bool:
        self._events.append(KeyUp(int(symbol)))
        return True

    def _native_mouse_pos(self, x: float, y: float) -> tuple[float, float]:
        """Convert pyglet's bottom-left window coordinates to top-left pixels."""
        ratio = float(getattr(self._window, "_window_pixel_ratio", 1.0) or 1.0)
        height = self._window_size[1]
        return x * ratio, height - y * ratio

    def _on_mouse_press(self, x: float, y: float, button: int, modifiers: int) -> bool:
        px, py = self._native_mouse_pos(x, y)
        self._events.append(MouseDown(self._to_logical((px, py)), int(button)))
        return True

    def _on_mouse_motion(self, x: float, y: float, dx: float, dy: float) -> bool:
        px, py = self._native_mouse_pos(x, y)
        self._events.append(MouseMove(self._to_logical((px, py))))
        return True

    def _on_mouse_drag(
        self, x: float, y: float, dx: float, dy: float, buttons: int, modifiers: int
    ) -> bool:
        px, py = self._native_mouse_pos(x, y)
        self._events.append(MouseMove(self._to_logical((px, py))))
        return True

    def _on_resize(self, width: int, height: int) -> None:
        if not self._initialized:
            return
        width, height = max(1, int(width)), max(1, int(height))
        if (width, height) == self._window_size:
            return
        self._set_window_size((width, height), enqueue=True)

    def _on_close(self) -> bool:
        self._events.append(QuitRequested())
        return True

    # -- presentation ---------------------------------------------------
    def _sync_presentation(self) -> None:
        """Fit the logical frame into the current window size.

        The render target is allocated at the window's pixel resolution (so
        text is rasterized at full native pixels); the logical 1280x720 design
        space is mapped onto it through ``World.render_scale``.
        """
        logical = self.config.window.size
        lw, lh = max(1, round(logical.width)), max(1, round(logical.height))
        ww, wh = self._window_size
        if (
            self._window_surface is None
            or self._window_surface.get_size() != (ww, wh)
        ):
            self._window_surface = gpu.Surface((ww, wh))
        if (ww, wh) == (lw, lh):
            self._scale = 1.0
            self._offset = Vec2(0.0, 0.0)
            self._screen = self._window_surface
            self._logical = None
        else:
            scale = min(ww / lw, wh / lh)
            rw = max(1, round(lw * scale))
            rh = max(1, round(lh * scale))
            self._scale = scale
            self._offset = Vec2((ww - rw) / 2.0, (wh - rh) / 2.0)
            if self._logical is None or self._logical.get_size() != (rw, rh):
                self._logical = gpu.Surface((rw, rh))
            self._screen = self._logical
        if self._world is not None:
            self._world.screen = self._screen
            self._world.render_scale = self._scale

    def _set_window_size(self, size: tuple[int, int], *, enqueue: bool) -> None:
        width, height = max(1, int(size[0])), max(1, int(size[1]))
        self._window_size = (width, height)
        if not self.config.window.fullscreen:
            self._windowed_size = (width, height)
        self._sync_presentation()
        if enqueue:
            self._events.append(WindowResized(Size(width, height)))

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        _enable_dpi_awareness()
        window = self.config.window
        self._windowed_size = _initial_window_size(window.size)
        self._window_size = (
            (_work_area() or (1280, 720))
            if window.fullscreen and self._headless
            else self._windowed_size
        )
        # A hidden 1x1 window keeps headless tests fast and flicker-free while
        # still providing a real OpenGL context for the render targets.
        native_size = (1, 1) if self._headless else self._window_size
        win = pyglet.window.Window(
            width=native_size[0],
            height=native_size[1],
            caption=self._caption,
            resizable=window.resizable,
            visible=not self._headless,
        )
        self._window = win
        win.push_handlers(
            on_key_press=self._on_key_press,
            on_key_release=self._on_key_release,
            on_mouse_press=self._on_mouse_press,
            on_mouse_motion=self._on_mouse_motion,
            on_mouse_drag=self._on_mouse_drag,
            on_resize=self._on_resize,
            on_close=self._on_close,
        )
        win.switch_to()
        if window.fullscreen and not self._headless:
            win.set_fullscreen(True)
        if window.icon is not None:
            with contextlib.suppress(Exception):
                win.set_icon(pyglet.image.load(os.fspath(window.icon)).get_image_data())
        self._window_size = self._window_size if self._headless else (win.width, win.height)
        self._window_surface = None
        self._logical = None
        self._sync_presentation()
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
            self._close_window()
            self._window_surface = None
            self._screen = None
            self._logical = None
            raise
        self._world = world
        self._world.set_scene(scene)
        self._initialized = True
        self._last_time = time.perf_counter()

    def toggle_fullscreen(self) -> None:
        """Toggle between windowed and fullscreen."""
        window = replace(
            self.config.window, fullscreen=not self.config.window.fullscreen
        )
        self._set_window_config(window)
        if not self._initialized:
            return
        if self._headless:
            if window.fullscreen:
                self._set_window_size(_work_area() or (1280, 720), enqueue=False)
            else:
                self._set_window_size(self._windowed_size, enqueue=False)
            return
        self._window.set_fullscreen(window.fullscreen)
        self._set_window_size(
            (self._window.width, self._window.height), enqueue=False
        )

    def toggle_show_fps(self) -> None:
        """Toggle showing the frame rate in the window title."""
        window = replace(
            self.config.window,
            show_fps_in_title=not self.config.window.show_fps_in_title,
        )
        self._set_window_config(window)
        if self._initialized and not window.show_fps_in_title:
            self._set_caption(self.config.window.title)

    def _set_window_config(self, window: WindowConfig) -> None:
        self.config = replace(self.config, window=window)
        if self._world is not None:
            self._world.config = self.config

    def _set_caption(self, text: str) -> None:
        self._caption = text
        if self._window is not None:
            with contextlib.suppress(Exception):
                self._window.caption = text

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

    def _close_window(self) -> None:
        win = self._window
        self._window = None
        if win is not None:
            with contextlib.suppress(Exception):
                win.close()

    def close(self) -> None:
        if self._initialized or self._window is not None:
            self._close_window()
            self._initialized = False
            self._window_surface = None
            self._screen = None
            self._logical = None
            self._scale = 1.0
            self._offset = Vec2(0.0, 0.0)
            self._events.clear()
            # Textures, FBOs, fonts and parsed assets belong to the closed GL
            # context; drop them so a later Game starts from a clean slate.
            gpu.clear_context_caches()
            from nextrpg import clear_caches

            clear_caches()

    # -- frame ----------------------------------------------------------
    def tick(self, dt: float | None = None) -> bool:
        """Process one frame. Returns False once the game has quit.

        ``dt`` is mostly for tests; when omitted the clock paces the frame at
        ``fps`` and supplies the elapsed time.
        """
        self._ensure_initialized()
        assert self._world is not None and self._window is not None
        if dt is None:
            frame = 1.0 / max(self.fps, 1e-6)
            now = time.perf_counter()
            elapsed = now - (self._last_time if self._last_time is not None else now)
            if elapsed < frame:
                time.sleep(frame - elapsed)
            self._last_time = time.perf_counter()
            dt = min(max(elapsed, 1e-3), 0.1) if elapsed > 0 else frame
            self._fps_estimate = (
                0.9 * self._fps_estimate + 0.1 * (1.0 / max(dt, 1e-3))
            )
        elif dt > 0:
            self._fps_estimate = 1.0 / dt
        self._window.switch_to()
        with contextlib.suppress(Exception):
            pyglet.clock.tick()
        self._window.dispatch_events()
        world = self._world
        for event in self._poll_events():
            world.dispatch(event)
        if not world.running:
            return False
        world.update(dt)
        world.render()
        self._present()
        self._window.flip()
        self._update_caption(dt)
        return world.running

    def _present(self) -> None:
        """Blit the native render target into the window surface and present."""
        window_surface = self._window_surface
        screen = self._screen
        if window_surface is None or screen is None:
            return
        ww, wh = self._window_size
        if screen is not window_surface:
            gpu.clear(window_surface, self.config.window.background.rgba)
            gpu.blit_surface(
                window_surface,
                screen,
                (
                    round(self._offset.x),
                    round(self._offset.y),
                    float(screen.width),
                    float(screen.height),
                ),
            )
        # The window surface already contains content + letterbox bars, so it
        # is presented over the full window (GL y-up coordinates).
        gpu.present(
            window_surface.texture,
            (ww, wh),
            (0.0, 0.0, float(ww), float(wh)),
            (ww, wh),
            self.config.window.background.rgba,
        )

    def _to_logical(self, pos: tuple[float, float]) -> Vec2:
        if self._screen is self._window_surface and self._scale == 1.0:
            return Vec2(pos[0], pos[1])
        return Vec2(
            (pos[0] - self._offset.x) / self._scale,
            (pos[1] - self._offset.y) / self._scale,
        )

    def _poll_events(self) -> list[InputEvent]:
        result: list[InputEvent] = []
        keys = self.config.keys
        queued = list(self._events)
        self._events.clear()
        for raw in queued:
            if isinstance(raw, WindowResized):
                self._set_window_size(
                    (round(raw.size.width), round(raw.size.height)), enqueue=False
                )
                result.append(raw)
            elif isinstance(raw, KeyDown):
                if is_key(raw, keys.fullscreen_toggle):
                    self.toggle_fullscreen()
                elif is_key(raw, keys.fps_toggle):
                    self.toggle_show_fps()
                else:
                    result.append(raw)
            else:
                result.append(raw)
        return result

    def _update_caption(self, dt: float) -> None:
        window = self.config.window
        if not window.show_fps_in_title:
            return
        self._caption_timer += dt
        if self._caption_timer < 0.25:
            return
        self._caption_timer = 0.0
        self._set_caption(f"{window.title}  {self._fps_estimate:.0f} FPS")
