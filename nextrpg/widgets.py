"""Panels, buttons, Tiled-driven widget layout and the in-game menu overlay.

Callers describe a menu declaratively::

    PanelSpec(
        "buttons",
        direction=ScrollDirection.HORIZONTAL,
        widgets=(
            ButtonSpec("start", GoTo(start_game)),   # action value ...
            ButtonSpec("exit", QuitGame()),          # ... or a callback
        ),
    )

A button's ``on_click`` may be a ready-made action (:class:`GoTo`,
:class:`AddChildWidget`, :class:`ReplaceWidget`, :class:`QuitGame`), a
callback taking ``(button, state)`` (or fewer arguments if unused), or None.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path
from typing import Any, cast

from nextrpg import gpu
from nextrpg.color import Color
from nextrpg.config import MenuConfig, TextConfig
from nextrpg.drawing import Canvas, Drawing, Text, blur_surface
from nextrpg.engine import Scene, SceneFactory, World
from nextrpg.geometry import Rect, Size, Vec2, clamp, ease_out
from nextrpg.gpu import Surface
from nextrpg.input import InputEvent, MouseDown, MouseMove, is_key
from nextrpg.tmx import TiledImageLayer, TiledObject, load_tmx


class ScrollDirection(Enum):
    HORIZONTAL = auto()
    VERTICAL = auto()


@dataclass(frozen=True)
class PanelSpec:
    """Buttons laid out in the TMX object region named ``name``."""

    name: str
    widgets: tuple[ButtonSpec, ...] = ()
    direction: ScrollDirection = ScrollDirection.VERTICAL
    loop: bool = True
    enter_animation: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.widgets, tuple):
            object.__setattr__(self, "widgets", tuple(self.widgets))


# -- actions returned by button callbacks ------------------------------------


@dataclass(frozen=True)
class AddChildWidget:
    """Open ``spec`` as a child panel (closed again with the cancel key)."""

    spec: PanelSpec


@dataclass(frozen=True)
class ReplaceWidget:
    """Swap the clicked button (or ``target``) for a new :class:`ButtonSpec`."""

    spec: ButtonSpec
    target: Button | None = None


@dataclass(frozen=True)
class GoTo:
    """Leave the current scene, fading to ``factory`` (or an existing scene)."""

    factory: SceneFactory | Scene


@dataclass(frozen=True)
class QuitGame:
    """Stop the game."""


_ACTIONS = (AddChildWidget, ReplaceWidget, GoTo, QuitGame)

type WidgetAction = AddChildWidget | ReplaceWidget | GoTo | QuitGame
type WidgetResult = WidgetAction | None
type ClickHandler = Callable[..., WidgetResult]
type OnClick = WidgetResult | ClickHandler


@dataclass(frozen=True, slots=True)
class ButtonSpec:
    """One button. ``on_click`` is an action value or a click callback."""

    label: str
    on_click: OnClick = None
    size: Size | None = None

    def with_label(self, label: str) -> ButtonSpec:
        return replace(self, label=label)





def _callback_args(handler: Callable[..., Any], button: Button, state: Any) -> tuple[Any, ...]:
    """Arguments to pass to a click callback: ``()`` / ``(button)`` / ``(button, state)``."""
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return (button, state)
    parameters = list(signature.parameters.values())
    if any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in parameters):
        return (button, state)
    positional = [
        p
        for p in parameters
        if p.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    required = [p for p in positional if p.default is inspect.Parameter.empty]
    count = len(required) if required else len(positional)
    if count <= 0:
        return ()
    if count == 1:
        return (button,)
    return (button, state)


# ---------------------------------------------------------------------------
# TMX widget layout loader
# ---------------------------------------------------------------------------


def clear_widget_cache() -> None:
    """Drop cached widget TMX files (see :func:`nextrpg.clear_caches`)."""
    load_tmx.cache_clear()


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def _hi_res_source(path: Path) -> Path | None:
    """A ``name@3x.*`` / ``name@2x.*`` hi-DPI sibling of ``path``, if any.

    Tiled layers keep referencing the logical-resolution image (so the map
    stays laid out in 1280x720 coordinates), while the engine draws the
    high-resolution artwork into the same logical box.
    """
    for factor in (3, 2):
        for suffix in _IMAGE_SUFFIXES:
            candidate = path.with_name(f"{path.stem}@{factor}x{suffix}")
            if candidate.is_file():
                return candidate
    return None


def _layer_drawing(layer: TiledImageLayer, base_dir: Path) -> Drawing:
    source = getattr(layer, "source", None)
    if source:
        path = base_dir / source
        hi_res = _hi_res_source(path)
        if hi_res is not None:
            image = layer.image
            if image is None:
                raise ValueError(
                    f"Image layer {getattr(layer, 'name', '?')!r} has no image."
                )
            width, height = image.size
            return Drawing(hi_res, logical_size=Size(width, height))
        if path.is_file():
            return Drawing(path)
    image = layer.image
    if image is None:
        raise ValueError(f"Image layer {getattr(layer, 'name', '?')!r} has no image.")
    return Drawing(image)


class WidgetLoader:
    """Reads image layers and named object rectangles from a Tiled map."""

    def __init__(self, tmx: Path | str) -> None:
        self.path = Path(tmx)
        self._tmx = load_tmx(str(self.path.resolve()), self.path.stat().st_mtime)

    def image_layer(self, name: str) -> Drawing:
        try:
            layer = self._tmx.get_layer_by_name(name)
        except ValueError as exc:
            raise KeyError(f"No layer named {name!r} in {self.path}.") from exc
        if not isinstance(layer, TiledImageLayer):
            raise TypeError(f"Layer {name!r} in {self.path} is not an image layer.")
        return _layer_drawing(layer, self.path.parent)

    def has_rect(self, name: str) -> bool:
        return any(getattr(obj, "name", None) == name for obj in self._objects())

    def rect(self, name: str) -> Rect:
        obj = self.object(name)
        return Rect(obj.x, obj.y, obj.width, obj.height)

    def object(self, name: str) -> TiledObject:
        for obj in self._objects():
            if getattr(obj, "name", None) == name:
                return obj
        raise KeyError(f"No object named {name!r} in {self.path}.")

    def panel(
        self,
        spec: PanelSpec,
        *,
        style: TextConfig | None = None,
        animate: bool | None = None,
        is_root: bool = True,
        parent: Panel | None = None,
        region: Rect | None = None,
    ) -> Panel:
        """Build a :class:`Panel` from ``spec`` using this loader."""
        return Panel(
            self,
            spec,
            parent=parent,
            style=style,
            animate=animate,
            is_root=is_root,
            region=region,
        )

    def _objects(self) -> Iterator[TiledObject]:
        layers = cast(Sequence[Iterable[TiledObject]], self._tmx.layers)
        indices = cast(Iterable[int], self._tmx.visible_object_groups)
        for index in indices:
            yield from layers[index]


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------


class Widget:
    def __init__(self, rect: Rect) -> None:
        self.rect = rect
        self.parent: Panel | None = None

    @property
    def root(self) -> Panel:
        if self.parent is not None:
            return self.parent.root
        if isinstance(self, Panel):
            return self
        raise RuntimeError(f"{self!r} has no parent panel.")

    @property
    def world(self) -> World:
        """The world running the scene that owns this widget."""
        panel: Panel | None = self if isinstance(self, Panel) else self.parent
        while panel is not None:
            if panel._world is not None:
                return panel._world
            panel = panel.parent
        raise RuntimeError(f"{self!r} is not attached to a running scene.")

    @property
    def scene(self) -> Scene:
        """The scene that owns this widget's panel (e.g. the parent map)."""
        panel: Panel | None = self if isinstance(self, Panel) else self.parent
        while panel is not None:
            if panel._scene is not None:
                return panel._scene
            panel = panel.parent
        raise RuntimeError(f"{self!r} is not attached to a running scene.")


_BUTTON_PADDING_X = 28.0
_BUTTON_PADDING_Y = 16.0
_BUTTON_RADIUS = 6
_BUTTON_FILL = Color(255, 255, 255, 40)
_BUTTON_FILL_SELECTED = Color(255, 255, 255, 72)
_BUTTON_BORDER = Color(255, 255, 255, 130)
_BUTTON_BORDER_SELECTED = Color(255, 255, 255, 235)


class Button(Widget):
    def __init__(self, spec: ButtonSpec, rect: Rect, style: TextConfig) -> None:
        super().__init__(rect)
        self.spec = spec
        self.style = style
        self._label = Text(spec.label, style)
        self._label_size = self._label.size(default_style=style)
        self._shadow_style = style.with_color(Color(0, 0, 0, 140))
        # The label already carries ``style`` on its runs, so the shadow must be
        # its own Text: passing the shadow as ``default_style`` would be ignored
        # and produced an offset white ghost (blurry-looking) instead of a dark
        # drop shadow.
        self._shadow_label = Text(spec.label, self._shadow_style)
        self.selected = False
        self.hovered = False

    def update(self, world: World) -> None:
        self.selected = False
        self.hovered = False

    def draw(self, canvas: Canvas, alpha: float = 1.0) -> None:
        selected = self.selected or self.hovered
        fill = _BUTTON_FILL_SELECTED if selected else _BUTTON_FILL
        border = _BUTTON_BORDER_SELECTED if selected else _BUTTON_BORDER
        canvas.rect(
            self.rect,
            fill.with_alpha(round(fill.a * alpha)),
            radius=_BUTTON_RADIUS,
            border_color=border.with_alpha(round(border.a * alpha)),
            border_width=2 if selected else 1,
        )
        pos = Vec2(
            self.rect.center.x - self._label_size.width / 2,
            self.rect.center.y - self._label_size.height / 2,
        )
        self._shadow_label.draw(canvas, pos + Vec2(2, 2), alpha=alpha * 0.8)
        self._label.draw(canvas, pos, default_style=self.style, alpha=alpha)


class Panel:
    """A group of buttons laid out inside a region from the TMX loader."""

    ANIMATION_DURATION = 0.22
    SLIDE_DISTANCE = 30.0

    def __init__(
        self,
        loader: WidgetLoader,
        spec: PanelSpec,
        *,
        parent: Panel | None = None,
        style: TextConfig | None = None,
        animate: bool | None = None,
        is_root: bool = False,
        region: Rect | None = None,
    ) -> None:
        self.loader = loader
        self.spec = spec
        self.parent = parent
        self.is_root = is_root
        self.style = style or TextConfig()
        self.region = region or loader.rect(spec.name)
        self.animate = (spec.enter_animation and not is_root) if animate is None else animate
        self.elapsed = 0.0
        self._child: Panel | None = None
        self._world: World | None = None
        self._scene: Scene | None = None
        self.buttons: list[Button] = []
        self.selected = 0
        self.scroll = 0.0
        self._scroll_target = 0.0
        self._build()

    # -- hierarchy ------------------------------------------------------
    @property
    def root(self) -> Panel:
        return self.parent.root if self.parent is not None else self

    @property
    def ready(self) -> bool:
        return not self.animate or self.elapsed >= self.ANIMATION_DURATION

    @property
    def active_panel(self) -> Panel:
        panel: Panel = self
        while panel._child is not None:
            panel = panel._child
        return panel

    # -- layout ---------------------------------------------------------
    def _build(self) -> None:
        widgets = self.spec.widgets
        region = self.region
        buttons: list[Button] = []
        if widgets:
            if self.spec.direction is ScrollDirection.HORIZONTAL:
                cell = region.width / len(widgets)
                for index, spec in enumerate(widgets):
                    label_size = Text(spec.label, self.style).size(default_style=self.style)
                    size = spec.size or Size(
                        label_size.width + _BUTTON_PADDING_X,
                        min(region.height, label_size.height + _BUTTON_PADDING_Y),
                    )
                    x = region.x + index * cell + (cell - size.width) / 2
                    y = region.y + (region.height - size.height) / 2
                    button = Button(spec, Rect(x, y, size.width, size.height), self.style)
                    button.parent = self
                    buttons.append(button)
            else:
                y = region.y
                content_width = max(1.0, region.width)
                for spec in widgets:
                    label_size = Text(spec.label, self.style).size(default_style=self.style)
                    if spec.size is not None:
                        size = spec.size
                    else:
                        size = Size(
                            content_width - 24,
                            label_size.height + _BUTTON_PADDING_Y,
                        )
                    x = region.x + (content_width - size.width) / 2
                    button = Button(spec, Rect(x, y, size.width, size.height), self.style)
                    button.parent = self
                    buttons.append(button)
                    y += size.height + 8
        self.buttons = buttons
        if self.buttons:
            self.selected = min(self.selected, len(self.buttons) - 1)
        else:
            self.selected = 0
        self._update_scroll_target()

    @property
    def _content_height(self) -> float:
        if not self.buttons:
            return 0.0
        if self.spec.direction is ScrollDirection.HORIZONTAL:
            return self.region.height
        return max(b.rect.bottom for b in self.buttons) - self.region.y

    @property
    def _scrollable(self) -> bool:
        return (
            self.spec.direction is ScrollDirection.VERTICAL
            and self._content_height > self.region.height
        )

    def _update_scroll_target(self) -> None:
        if not self._scrollable or not self.buttons:
            self._scroll_target = 0.0
            return
        button = self.buttons[self.selected]
        top = button.rect.top - self.region.y
        height = button.rect.height
        target = clamp(
            top - (self.region.height - height) / 2,
            0.0,
            self._content_height - self.region.height,
        )
        self._scroll_target = target

    def _button_rect(self, button: Button) -> Rect:
        return button.rect.moved(Vec2(0, -self.scroll + self._slide))

    @property
    def _animation_progress(self) -> float:
        if not self.animate or self.ANIMATION_DURATION <= 0:
            return 1.0
        return clamp(self.elapsed / self.ANIMATION_DURATION, 0.0, 1.0)

    @property
    def _slide(self) -> float:
        if not self.animate or self.is_root:
            return 0.0
        return (1.0 - ease_out(self._animation_progress)) * self.SLIDE_DISTANCE

    # -- input ----------------------------------------------------------
    def update(self, dt: float, world: World) -> None:
        self.elapsed += dt
        if self._scrollable:
            self.scroll += (self._scroll_target - self.scroll) * min(1.0, dt * 12.0)
        if self._child is not None:
            self._child.update(dt, world)

    def handle(self, event: InputEvent, world: World) -> bool:
        if not self.ready:
            return True
        if self._child is not None:
            if self._child.ready:
                self._child.handle(event, world)
            return True
        keys = world.config.keys
        if is_key(event, keys.cancel) and self.parent is not None:
            self.parent._close_child()
            return True
        if is_key(event, keys.confirm):
            self._activate_selected(world)
            return True
        if self.spec.direction is ScrollDirection.HORIZONTAL:
            previous_key, next_key = keys.left, keys.right
        else:
            previous_key, next_key = keys.up, keys.down
        if is_key(event, previous_key):
            self._move_selection(-1, world)
            return True
        if is_key(event, next_key):
            self._move_selection(1, world)
            return True
        if isinstance(event, MouseMove):
            hovered = self._button_at(event.pos)
            if hovered is not None:
                self.selected = hovered
                self._update_scroll_target()
            return True
        if isinstance(event, MouseDown) and event.button == 1:
            hovered = self._button_at(event.pos)
            if hovered is not None:
                self.selected = hovered
                self._update_scroll_target()
                self._activate_selected(world)
                return True
            return True
        return False

    def _button_at(self, pos: Vec2) -> int | None:
        if not self.region.contains(pos):
            return None
        for index, button in enumerate(self.buttons):
            if self._button_rect(button).contains(pos):
                return index
        return None

    def _move_selection(self, step: int, world: World) -> None:
        if not self.buttons:
            return
        count = len(self.buttons)
        target = self.selected + step
        if target < 0 or target >= count:
            if not self.spec.loop:
                return
            target %= count
        self.selected = target
        self._update_scroll_target()

    def _activate_selected(self, world: World) -> None:
        if not self.buttons:
            return
        button = self.buttons[self.selected]
        handler = button.spec.on_click
        if handler is None:
            result = None
        elif isinstance(handler, _ACTIONS):
            result = handler
        elif callable(handler):
            result = handler(*_callback_args(handler, button, world.state))
        else:
            raise TypeError(
                f"Button {button.spec.label!r} has unsupported on_click {handler!r}; "
                "expected a callback or an action (GoTo, QuitGame, ...)."
            )
        self._apply_result(result, button, world)

    def _apply_result(self, result: WidgetResult, button: Button, world: World) -> None:
        match result:
            case None:
                return
            case AddChildWidget(spec=spec):
                self._child = Panel(
                    self.loader,
                    spec,
                    parent=self,
                    style=self.style,
                    animate=spec.enter_animation,
                )
            case ReplaceWidget(spec=spec, target=target):
                target = target or button
                for index, candidate in enumerate(self.buttons):
                    if candidate is target:
                        widgets = list(self.spec.widgets)
                        widgets[index] = spec
                        self.spec = replace(self.spec, widgets=tuple(widgets))
                        self._build()
                        break
            case GoTo(factory=factory):
                if isinstance(factory, Scene):
                    scene = factory
                    world.go(lambda _world: scene)
                else:
                    world.go(factory)
            case QuitGame():
                world.quit()
            case _:
                raise TypeError(
                    f"Button callback returned unsupported result {result!r}."
                )

    def _close_child(self) -> None:
        self._child = None

    def _bind_context(self, world: World, scene: Scene) -> None:
        self._world = world
        self._scene = scene

    # -- drawing --------------------------------------------------------
    def draw(self, canvas: Canvas, world: World) -> None:
        alpha = ease_out(self._animation_progress) if self.animate else 1.0
        offset_y = self._slide if self.animate else 0.0
        clip = canvas.clip(self.region) if self._scrollable else nullcontext()
        with clip:
            for index, button in enumerate(self.buttons):
                rect = button.rect.moved(Vec2(0, offset_y - self.scroll))
                if self.spec.direction is ScrollDirection.VERTICAL and (
                    rect.bottom <= self.region.top or rect.top >= self.region.bottom
                ):
                    continue
                original = button.rect
                button.rect = rect
                button.selected = index == self.selected
                try:
                    button.draw(canvas, alpha=alpha)
                finally:
                    button.rect = original
        if self._child is not None:
            self._child.draw(canvas, world)


class PanelScene(Scene):
    """A scene whose whole content is one root :class:`Panel`."""

    def __init__(self, panel: Panel, background: Drawing | None = None) -> None:
        self.panel = panel
        self.background = background

    @classmethod
    def from_tmx(
        cls,
        tmx: Path | str,
        spec: PanelSpec,
        *,
        style: TextConfig | None = None,
        background: str | Drawing | None = None,
        loader: WidgetLoader | None = None,
    ) -> PanelScene:
        """Build a panel scene straight from a TMX file.

        ``background`` may name an image layer in the same TMX file or be a
        :class:`Drawing` directly.
        """
        loader = loader or WidgetLoader(tmx)
        panel = loader.panel(spec, style=style, is_root=True, animate=False)
        backdrop: Drawing | None
        if isinstance(background, str):
            backdrop = loader.image_layer(background)
        else:
            backdrop = background
        return cls(panel, backdrop)

    def enter(self, world: World) -> None:
        self.panel.is_root = True
        self.panel.animate = False
        self.panel._bind_context(world, self)

    def update(self, dt: float, world: World) -> None:
        self.panel.update(dt, world)

    def handle(self, event: InputEvent, world: World) -> None:
        self.panel.handle(event, world)

    def draw(self, canvas: Canvas, world: World) -> None:
        if self.background is not None:
            self.background.blit(canvas, Vec2(0, 0))
        self.panel.draw(canvas, world)


class MenuOverlay(Scene):
    """In-game menu drawn over a blurred snapshot of the parent scene."""

    def __init__(
        self,
        parent: Scene,
        config: MenuConfig,
        style: TextConfig | None = None,
    ) -> None:
        self.parent_scene = parent
        self.menu_config = config
        self.loader = WidgetLoader(config.tmx)
        self.panel = Panel(
            self.loader,
            config.build(),
            style=style,
            animate=True,
            is_root=True,
        )
        self.panel.animate = True
        self._backdrop: Surface | None = None
        self._backdrop_size: tuple[int, int] | None = None
        self.panel.ANIMATION_DURATION = max(0.0, config.enter_duration)

    def enter(self, world: World) -> None:
        self.panel._bind_context(world, self.parent_scene)

    def draw_backdrop(self, canvas: Canvas, world: World) -> None:
        pixel_size = canvas.surface.get_size()
        if self._backdrop is None or self._backdrop_size != pixel_size:
            w, h = max(1, pixel_size[0]), max(1, pixel_size[1])
            surface = gpu.Surface((w, h))
            parent_canvas = Canvas(
                surface, scale=canvas.scale, logical_size=canvas.size
            )
            parent_canvas.fill(world.config.window.background)
            self.parent_scene.draw(parent_canvas, world)
            if self.menu_config.blur:
                surface = blur_surface(surface, 10 * canvas.scale)
            # Bake the dim into the cached backdrop once instead of blending a
            # full-screen translucent rect on every frame.
            Canvas(surface, scale=canvas.scale, logical_size=canvas.size).rect(
                Rect(0, 0, *canvas.size), self.menu_config.dim
            )
            self._backdrop = surface
            self._backdrop_size = pixel_size
        assert self._backdrop is not None
        canvas.blit_pixels(self._backdrop, (0, 0))

    def update(self, dt: float, world: World) -> None:
        self.panel.update(dt, world)

    def handle(self, event: InputEvent, world: World) -> None:
        if (
            self.panel._child is None
            and self.panel.ready
            and is_key(event, world.config.keys.menu)
        ):
            world.pop_scene()
            return
        self.panel.handle(event, world)

    def draw(self, canvas: Canvas, world: World) -> None:
        self.draw_backdrop(canvas, world)
        self.panel.draw(canvas, world)
