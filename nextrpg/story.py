"""The story DSL: compile-once syntax lowering, effects and the runner.

Story functions are ordinary Python functions containing two kinds of sugar:

* ``target: "message"`` and ``target[options]: "message"`` — dialogue lines
  (lowered to ``yield target.say(...)``);
* standalone calls to story **commands** (``fade_out_character(npc)``,
  ``wait(0.5)``, ...) — lowered to ``yield command(...)``; and calls to other
  story functions — lowered to ``yield from other_story(...)``.

The transformation is done once per function, understands closures, and
compiles with the original filename and line numbers so tracebacks point at
the story source. Calls are only rewritten when the name resolves (in the
function's globals) to an object that is actually a command/story — a user
function named ``say`` or a method called ``x.say()`` is left alone.
"""

from __future__ import annotations

import ast
import inspect
import math
import textwrap
from collections.abc import Callable, Generator
from dataclasses import dataclass, replace
from enum import Enum, auto
from functools import wraps
from types import GeneratorType, MethodType
from typing import TYPE_CHECKING, Any, cast

from nextrpg import gpu
from nextrpg.color import BLACK, BLUE, Color
from nextrpg.config import CutsceneConfig, SayConfig
from nextrpg.drawing import Canvas, Drawing, Text, TextLayout
from nextrpg.geometry import Rect, Size, Vec2, clamp, ease_out
from nextrpg.gpu import Surface
from nextrpg.input import InputEvent, is_key

if TYPE_CHECKING:
    from nextrpg.character import Character
    from nextrpg.map import MapScene

DISMISS_EVENT: Any = object()
"""Return this from a story to stop an NPC event from ever triggering again."""

_COMMAND_ATTR = "__nextrpg_command__"
_STORY_ATTR = "__nextrpg_story__"
_IMPL_ATTR = "__nextrpg_story_impl__"


class StoryCompileError(RuntimeError):
    """Raised when a story function cannot be compiled."""


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------


class Effect:
    """A unit of work yielded by a story and driven by the active scene."""

    result: Any = None

    def start(self, scene: MapScene) -> None:
        """Called once when the effect becomes current."""

    def update(self, dt: float, scene: MapScene) -> bool:
        """Advance by ``dt`` seconds; return True when the effect is done."""
        return True

    def handle(self, event: InputEvent, scene: MapScene) -> bool:
        """Handle an input event; return True if consumed."""
        return False

    def draw(self, canvas: Canvas, scene: MapScene) -> None:
        """Draw the effect on top of the scene."""


@dataclass(slots=True)
class Wait(Effect):
    seconds: float = 0.0

    def __post_init__(self) -> None:
        self._elapsed = 0.0

    def update(self, dt: float, scene: MapScene) -> bool:
        self._elapsed += dt
        return self._elapsed >= self.seconds


class Letterbox(Effect):
    """Cinematic bars sliding in (``show=True``) or out.

    Showing bars registers them on the scene so they stay on screen for the
    whole cutscene while the story's dialogue effects come and go; the final
    ``Letterbox(False)`` slides them away and clears the registration.
    """

    def __init__(self, show: bool, config: CutsceneConfig) -> None:
        self.show = show
        self.config = config
        self._elapsed = 0.0
        self._start_progress = 0.0
        self._bar_color: Color | None = None

    def start(self, scene: MapScene) -> None:
        cfg = self.config
        self._bar_color = cfg.bar_color or scene.world.config.window.background
        previous = getattr(scene, "_letterbox", None)
        self._elapsed = 0.0
        if previous is not None and previous is not self:
            self._start_progress = previous._progress
        else:
            self._start_progress = 0.0 if self.show else 1.0
        scene._letterbox = self

    def update(self, dt: float, scene: MapScene) -> bool:
        self._elapsed += dt
        if self._elapsed >= max(self.config.duration, 1e-6):
            self._elapsed = max(self.config.duration, 1e-6)
            if not self.show and getattr(scene, "_letterbox", None) is self:
                scene._letterbox = None
            return True
        return False

    @property
    def _progress(self) -> float:
        raw = clamp(self._elapsed / max(self.config.duration, 1e-6), 0.0, 1.0)
        shown = ease_out(raw)
        if self.show:
            return self._start_progress + (1.0 - self._start_progress) * shown
        return self._start_progress * (1.0 - shown)

    def draw(self, canvas: Canvas, scene: MapScene) -> None:
        self._draw_bars(canvas, scene)

    def _draw_bars(self, canvas: Canvas, scene: MapScene) -> None:
        height = canvas.size.height * self.config.bars_ratio * self._progress
        if height <= 0:
            return
        color = self._bar_color or scene.world.config.window.background
        width = canvas.size.width
        canvas.rect(Rect(0, 0, width, height), color)
        canvas.rect(Rect(0, canvas.size.height - height, width, height), color)


class FadeOutCharacter(Effect):
    """Fade a character sprite out, then hide it."""

    def __init__(self, character: Character, duration: float | None = None) -> None:
        self.character = character
        self.duration = duration
        self._elapsed = 0.0
        self._resolved_duration = 0.4

    def start(self, scene: MapScene) -> None:
        if self.duration is not None:
            self._resolved_duration = max(self.duration, 1e-6)

    def update(self, dt: float, scene: MapScene) -> bool:
        self._elapsed += dt
        progress = clamp(self._elapsed / self._resolved_duration, 0.0, 1.0)
        self.character.alpha = 1.0 - ease_out(progress)
        if progress >= 1.0:
            self.character.alpha = 0.0
            self.character.visible = False
            return True
        return False


class AvatarPosition(Enum):
    LEFT = auto()
    RIGHT = auto()


def _color_tuple(color: Color) -> tuple[float, float, float, float]:
    return (color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0)


def _build_bubble_layer(
    bubble: Rect,
    tail_points: list[Vec2],
    cfg: SayConfig,
    scale: float = 1.0,
) -> tuple[Surface, tuple[int, int], Vec2]:
    """Render the bubble body plus slanted tail into one cached RGBA layer.

    Built at the canvas' pixel ``scale`` so rounded corners and the outline
    are rasterized at native resolution by the GPU signed-distance shaders.
    The silhouette (body + tail) is drawn opaque into a mask first and tinted
    in one pass, so translucent bubble colours never double-blend where the
    tail meets the body.
    """
    if scale != 1.0:
        bubble = Rect(
            bubble.x * scale,
            bubble.y * scale,
            bubble.width * scale,
            bubble.height * scale,
        )
        tail_points = [Vec2(p.x * scale, p.y * scale) for p in tail_points]
        radius = round(cfg.border_radius * scale)
        border_width = (
            max(1, round(cfg.border_width * scale)) if cfg.border_width > 0 else 0
        )
    else:
        radius = cfg.border_radius
        border_width = cfg.border_width
    xs = [bubble.left, bubble.right, *(p.x for p in tail_points)]
    ys = [bubble.top, bubble.bottom, *(p.y for p in tail_points)]
    left = math.floor(min(xs)) - 1
    top = math.floor(min(ys)) - 1
    width = math.ceil(max(xs)) - left + 2
    height = math.ceil(max(ys)) - top + 2
    layer_size = (max(1, width), max(1, height))
    origin = Vec2(left / scale, top / scale)
    pixel_origin = (left, top)
    rect_x = bubble.x - left
    rect_y = bubble.y - top
    rect_w = bubble.width
    rect_h = bubble.height
    tail = [(p.x - left, p.y - top) for p in tail_points]

    # 1. Opaque white silhouette (body + tail union) -> mask.
    mask = Surface(layer_size)
    gpu.clear(mask, (0, 0, 0, 0))
    gpu.draw_rounded_rect(mask, rect_x, rect_y, rect_w, rect_h, radius, 0.0, (1.0, 1.0, 1.0, 1.0))
    if tail:
        (ax, ay), (bx, by), (cx, cy) = tail
        gpu.draw_triangles(
            mask,
            [
                (
                    ax, ay, 1.0, 1.0, 1.0, 1.0,
                    bx, by, 1.0, 1.0, 1.0, 1.0,
                    cx, cy, 1.0, 1.0, 1.0, 1.0,
                )
            ],
        )

    # 2. Tint the mask in a single blended pass.
    layer = Surface(layer_size)
    gpu.clear(layer, (0, 0, 0, 0))
    lw, lh = layer_size
    gpu.blit_texture(
        layer,
        mask.texture,
        (0.0, 0.0, float(lw), float(lh)),
        (0.0, 0.0, float(lw), float(lh)),
        layer_size,
        tint=_color_tuple(cfg.background),
    )

    # 3. Outline (skipping the body edge where the tail joins), then tail edges.
    border = cfg.border_color
    if border is not None and border_width > 0:
        border_rgba = _color_tuple(border)
        if tail:
            cut0 = round(min(tail[0][0], tail[1][0]))
            cut1 = round(max(tail[0][0], tail[1][0]))
            for clip_x, clip_w in ((0, cut0), (cut1, lw - cut1)):
                if clip_w <= 0:
                    continue
                gpu.set_scissor(layer, (clip_x, 0, clip_w, lh))
                gpu.draw_rounded_rect(
                    layer, rect_x, rect_y, rect_w, rect_h, radius, border_width, border_rgba
                )
            gpu.reset_scissor()
        else:
            gpu.draw_rounded_rect(
                layer, rect_x, rect_y, rect_w, rect_h, radius, border_width, border_rgba
            )
        if tail:
            apex = Vec2(*tail[2])
            line_canvas = Canvas(layer)
            for base in tail[:2]:
                line_canvas.line(Vec2(*base), apex, border, width=border_width)
    return layer, pixel_origin, origin


class Say(Effect):
    """A dialogue bubble with name plate, optional avatar and typewriter text."""

    def __init__(
        self,
        character: Character | None,
        message: str | Text | Drawing,
        options: tuple[Any, ...] = (),
    ) -> None:
        self.character = character
        self.message = message
        self.options = options
        self._cfg: SayConfig | None = None
        self._text_style: Any = None
        self._name_style: Any = None
        self._position = AvatarPosition.LEFT
        self._name_override: str | None = None
        self._avatar_override: Drawing | None = None
        self._text: Text = Text("")
        self._text_layout: TextLayout | None = None
        self._name: str | None = None
        self._name_text: Text | None = None
        self._name_layout: TextLayout | None = None
        self._avatar: Drawing | None = None
        self._time = 0.0
        self._out_time = 0.0
        self._force_full = False
        self._finished = False
        self._state = "in"
        self._bubble_key: tuple[Any, ...] | None = None
        self._bubble_layer: Surface | None = None
        self._bubble_origin = Vec2(0, 0)
        self._bubble_pixel_origin = (0, 0)

    # -- lifecycle ------------------------------------------------------
    def start(self, scene: MapScene) -> None:
        cfg = scene.world.config.say
        name_override: str | None = None
        avatar_override: Drawing | None = None
        position = AvatarPosition.LEFT
        for option in self.options:
            match option:
                case SayConfig():
                    cfg = option
                case AvatarPosition():
                    position = option
                case str():
                    name_override = option
                case Drawing():
                    avatar_override = option
                case int():
                    cfg = replace(cfg, text_delay=option / 1000.0)
                case _:
                    raise TypeError(
                        "Unsupported dialogue option "
                        f"{option!r}; expected SayConfig, AvatarPosition, str, "
                        "Drawing or int (milliseconds)."
                    )
        self._cfg = cfg
        app_config = scene.world.config
        self._text_style = cfg.text or app_config.text.with_color(BLACK)
        self._name_style = cfg.name_text or self._text_style.with_color(BLUE)
        self._position = position
        self._name_override = name_override
        self._avatar_override = avatar_override

        message = self.message
        if isinstance(message, str):
            self._text = Text(message, self._text_style)
        elif isinstance(message, Drawing):
            self._text = Text(message)
        elif isinstance(message, Text):
            self._text = message
        else:
            raise TypeError(f"Unsupported dialogue message: {message!r}")

        avatar: Drawing | None = avatar_override
        name: str | None = name_override
        if self.character is not None:
            if avatar is None:
                avatar = self.character.spec.avatar
            if name is None:
                name = self.character.name
        if name is None and self.character is None:
            name = name_override
        self._name = name or None
        self._avatar = avatar

        avatar_width = (avatar.width + cfg.avatar_gap) if avatar else 0.0
        wrap = max(120, int(cfg.max_width - 2 * cfg.padding - avatar_width))
        self._text_layout = self._text.layout(wrap, self._text_style)
        if self._name:
            self._name_text = Text(self._name, self._name_style)
            self._name_layout = self._name_text.layout(None, self._name_style)
        else:
            self._name_text = None
            self._name_layout = None

    def update(self, dt: float, scene: MapScene) -> bool:
        if self._state == "out":
            self._out_time += dt
            if self._out_time >= (self._cfg.fade_duration if self._cfg else 0.0):
                self._finished = True
                return True
            return False
        self._time += dt
        return False

    def handle(self, event: InputEvent, scene: MapScene) -> bool:
        cfg = self._cfg
        if cfg is None or not is_key(event, scene.world.config.keys.confirm):
            return False
        if self._state == "out":
            return True
        if not self._fully_revealed:
            self._force_full = True
            return True
        self._state = "out"
        self._out_time = 0.0
        return True

    @property
    def _total_chars(self) -> int:
        return self._text_layout.total_chars if self._text_layout else 0

    @property
    def _reveal(self) -> float:
        if self._force_full:
            return float(self._total_chars)
        delay = self._cfg.text_delay if self._cfg else 0.015
        if delay <= 0:
            return float(self._total_chars)
        return min(float(self._total_chars), self._time / delay)

    @property
    def _fully_revealed(self) -> bool:
        return self._reveal >= self._total_chars

    # -- geometry -------------------------------------------------------
    def _bubble_geometry(
        self, scene: MapScene, canvas: Canvas
    ) -> tuple[Rect, list[Vec2], bool]:
        cfg = self._cfg
        assert cfg is not None and self._text_layout is not None
        screen_w, screen_h = canvas.size.width, canvas.size.height

        text_size = self._text_layout.size
        name_size = self._name_layout.size if self._name_layout else Size(0, 0)
        content_w = max(text_size.width, name_size.width)
        name_h = (name_size.height + cfg.name_gap) if self._name_layout else 0.0
        content_h = name_h + text_size.height
        avatar_w = self._avatar.width if self._avatar else 0.0
        avatar_h = self._avatar.height if self._avatar else 0.0
        inner_h = max(content_h, avatar_h)
        total_w = 2 * cfg.padding + content_w + (avatar_w + cfg.avatar_gap if self._avatar else 0.0)
        total_h = 2 * cfg.padding + inner_h

        tail_points: list[Vec2] = []
        character_above = False
        if self.character is not None:
            char_rect = scene.screen_rect_of(self.character)
            char_center = char_rect.center
            # Character in the lower half of the screen: bubble above it.
            character_above = char_center.y > screen_h * 0.45
            margin = cfg.screen_margin
            center_x = clamp(
                char_center.x,
                margin + total_w / 2,
                max(margin + total_w / 2, screen_w - margin - total_w / 2),
            )
            if character_above:
                bottom = char_rect.top - cfg.bubble_gap - cfg.tail_height
                bubble = Rect(center_x - total_w / 2, bottom - total_h, total_w, total_h)
            else:
                top = char_rect.bottom + cfg.bubble_gap + cfg.tail_height
                bubble = Rect(center_x - total_w / 2, top, total_w, total_h)
            tail_points = self._tail_points(cfg, bubble, char_center, character_above)
        else:
            bubble = Rect(
                (screen_w - total_w) / 2,
                (screen_h - total_h) / 2,
                total_w,
                total_h,
            )
        return bubble, tail_points, character_above

    @staticmethod
    def _tail_points(
        cfg: SayConfig, bubble: Rect, char_center: Vec2, above: bool
    ) -> list[Vec2]:
        """The slanted tail triangle: base on the bubble edge, apex outside.

        Like the original engine the tail is a scalene triangle — the tip sits
        near the bubble's centre line (shifted ``tail_offset`` towards the
        speaker) while the base stretches away from the speaker, producing the
        tilted comic-bubble look instead of a symmetric tick.
        """
        height, w1, w2 = cfg.tail_height, cfg.tail_width1, cfg.tail_width2
        base_y = bubble.bottom if above else bubble.top
        apex_y = base_y + height if above else base_y - height
        if char_center.x <= bubble.center.x:
            apex_x = bubble.center.x + cfg.tail_offset
            base_left = apex_x + w1
            base_right = apex_x + w2
        else:
            apex_x = bubble.center.x - cfg.tail_offset
            base_left = apex_x - w2
            base_right = apex_x - w1
        # Keep the whole tail on the bubble's straight edge section.
        inset = cfg.border_radius + 2.0
        low = bubble.left + inset
        high = max(low, bubble.right - inset)
        leftmost = min(apex_x, base_left)
        rightmost = max(apex_x, base_right)
        if rightmost - leftmost > high - low:
            dx = (low + high) / 2 - (leftmost + rightmost) / 2
        elif leftmost < low:
            dx = low - leftmost
        elif rightmost > high:
            dx = high - rightmost
        else:
            dx = 0.0
        apex_x += dx
        return [
            Vec2(base_left + dx, base_y),
            Vec2(base_right + dx, base_y),
            Vec2(apex_x, apex_y),
        ]

    # -- drawing --------------------------------------------------------
    def draw(self, canvas: Canvas, scene: MapScene) -> None:
        cfg = self._cfg
        if cfg is None or self._text_layout is None:
            return
        if self._state == "out":
            alpha = 1.0 - ease_out(clamp(self._out_time / max(cfg.fade_duration, 1e-6), 0.0, 1.0))
        else:
            alpha = ease_out(clamp(self._time / max(cfg.fade_duration, 1e-6), 0.0, 1.0))
        if alpha <= 0:
            return

        bubble, tail_points, _ = self._bubble_geometry(scene, canvas)
        # Bubble body + tail + border live on a translucent layer that is
        # cached while the geometry is unchanged (the fade/typewriter only
        # changes the blit alpha, not the layer itself). The layer is built
        # at the canvas' pixel scale so its outline stays crisp on high-DPI
        # targets.
        scale = canvas.scale
        key = (bubble, tuple(tail_points), scale)
        if key != self._bubble_key or self._bubble_layer is None:
            (
                self._bubble_layer,
                self._bubble_pixel_origin,
                self._bubble_origin,
            ) = _build_bubble_layer(bubble, tail_points, cfg, scale)
            self._bubble_key = key
        canvas.blit_pixels(self._bubble_layer, self._bubble_pixel_origin, alpha=alpha)

        # text column origin
        text_size = self._text_layout.size
        name_size = self._name_layout.size if self._name_layout else Size(0, 0)
        name_h = (name_size.height + cfg.name_gap) if self._name_layout else 0.0
        content_h = name_h + text_size.height
        avatar_w = (self._avatar.width + cfg.avatar_gap) if self._avatar else 0.0
        avatar_h = self._avatar.height if self._avatar else 0.0
        inner_h = max(content_h, avatar_h)
        column_x = bubble.x + cfg.padding
        if self._avatar is not None and self._position is AvatarPosition.LEFT:
            column_x += avatar_w
        column_y = bubble.y + cfg.padding + (inner_h - content_h) / 2

        if self._name_text is not None and self._name_layout is not None:
            self._name_text.draw(
                canvas,
                Vec2(column_x, column_y),
                default_style=self._name_style,
                alpha=alpha,
            )
        self._text.draw(
            canvas,
            Vec2(column_x, column_y + name_h),
            wrap=max(120, int(cfg.max_width - 2 * cfg.padding - avatar_w)),
            default_style=self._text_style,
            reveal=self._reveal,
            alpha=alpha,
        )
        if self._avatar is not None:
            avatar_y = bubble.y + cfg.padding + (inner_h - avatar_h) / 2
            if self._position is AvatarPosition.LEFT:
                avatar_x = bubble.x + cfg.padding
            else:
                avatar_x = bubble.right - cfg.padding - self._avatar.width
            self._avatar.blit(canvas, Vec2(avatar_x, avatar_y), alpha=alpha)

        if self._fully_revealed and self._state != "out":
            blink = 0.55 + 0.45 * math.sin(self._time * 7.0)
            tip_x = bubble.right - 22
            tip_y = bubble.bottom - 14
            canvas.polygon(
                [Vec2(tip_x - 6, tip_y - 5), Vec2(tip_x + 6, tip_y - 5), Vec2(tip_x, tip_y + 4)],
                Color(90, 110, 200, round(255 * blink * alpha)),
            )


# ---------------------------------------------------------------------------
# Commands (module-level story commands wrapped by the compiler)
# ---------------------------------------------------------------------------


def command(fn: Callable[..., Effect]) -> Callable[..., Effect]:
    """Mark a function as a story command (bare calls are auto-yielded)."""
    setattr(fn, _COMMAND_ATTR, True)
    return fn


@command
def say(target: Any, message: str | Text | Drawing, *options: Any) -> Say:
    """Explicit form of the ``target: "message"`` dialogue syntax."""
    return target.say(message, *options)


@command
def wait(seconds: float) -> Wait:
    return Wait(seconds)


@command
def fade_out_character(character: Character, duration: float | None = None) -> FadeOutCharacter:
    return FadeOutCharacter(character, duration)


# ---------------------------------------------------------------------------
# Story compiler
# ---------------------------------------------------------------------------


class _LowerStory(ast.NodeTransformer):
    """AST pass: annotation dialogue and standalone command/story calls."""

    def __init__(self, namespace: dict[str, Any], local_names: set[str]) -> None:
        self.namespace = namespace
        self.local_names = local_names

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        func = node.func
        if not isinstance(func, ast.Name) or func.id in self.local_names:
            return node
        target = self.namespace.get(func.id)
        if target is None:
            return node
        is_command = bool(getattr(target, _COMMAND_ATTR, False))
        is_story = callable(target) and getattr(target, _STORY_ATTR, None) is not None
        if not (is_command or is_story):
            return node
        parent = getattr(node, "_story_parent", None)
        if not isinstance(parent, (ast.Expr, ast.Yield, ast.YieldFrom)):
            kind = "command" if is_command else "story"
            raise StoryCompileError(
                f"Line {node.lineno}: {kind} call `{func.id}(...)` must be a "
                "standalone statement (it is auto-yielded) or explicitly "
                "`yield`ed; its return value cannot be captured."
            )
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        self.generic_visit(node)
        if node.value is not None:
            return node
        target = node.target
        if isinstance(target, ast.Name):
            base: ast.expr = ast.Name(id=target.id, ctx=ast.Load())
            extra: list[ast.expr] = []
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            base = ast.Name(id=target.value.id, ctx=ast.Load())
            slice_node = target.slice
            if isinstance(slice_node, ast.Tuple):
                extra = list(slice_node.elts)
            else:
                extra = [slice_node]
        else:
            raise StoryCompileError(
                f"Line {node.lineno}: dialogue statement must look like "
                "`speaker: \"...\"`, `speaker[options]: \"...\"` or "
                "`scene[\"Name\"]: \"...\"`."
            )
        call = ast.Call(
            func=ast.Attribute(value=base, attr="say", ctx=ast.Load()),
            args=[node.annotation, *extra],
            keywords=[],
        )
        lowered = ast.Expr(value=ast.Yield(value=call))
        return ast.copy_location(lowered, node)

    def visit_Expr(self, node: ast.Expr) -> ast.AST:
        self.generic_visit(node)
        value = node.value
        if not isinstance(value, ast.Call):
            return node
        func = value.func
        if not isinstance(func, ast.Name) or func.id in self.local_names:
            return node
        target = self.namespace.get(func.id)
        if target is None:
            return node
        if getattr(target, _COMMAND_ATTR, False):
            return ast.copy_location(ast.Expr(value=ast.Yield(value=value)), node)
        if callable(target) and getattr(target, _STORY_ATTR, None) is not None:
            return ast.copy_location(
                ast.Expr(value=ast.YieldFrom(value=value)), node
            )
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        return node  # do not lower inside lambdas (cannot yield there)

    def visit_ListComp(self, node: ast.ListComp) -> ast.AST:
        return node

    def visit_SetComp(self, node: ast.SetComp) -> ast.AST:
        return node

    def visit_DictComp(self, node: ast.DictComp) -> ast.AST:
        return node

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.AST:
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        raise StoryCompileError(
            "async def is not supported for story functions; use plain def."
        )


def _assigned_names(func: ast.FunctionDef) -> set[str]:
    names: set[str] = set()
    args = func.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        names.add(arg.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    for node in ast.walk(func):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            # names assigned in nested function scopes do not shadow here,
            # but the false positive only means "do not auto-yield", which is
            # the safe direction.
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node is not func:
                names.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
    return names


def _compile_function(
    fn: Callable[..., Any], extra_locals: dict[str, Any] | None = None
) -> Callable[..., Any]:
    if getattr(fn, "__name__", None) == "<lambda>":
        raise StoryCompileError(
            "Lambdas cannot be stories; the DSL needs a function with a def "
            "and accessible source."
        )
    try:
        lines, start_lineno = inspect.getsourcelines(fn)
    except (OSError, TypeError) as exc:
        raise StoryCompileError(
            f"Cannot read source for {fn!r}. The story DSL needs a function "
            "defined in a .py file (not a lambda, REPL/exec definition or "
            "source-less deployment). Use the explicit form — call "
            "target.say(...) / yield effects — or define a normal function. "
            f"Original error: {exc}"
        ) from exc
    filename = inspect.getsourcefile(fn) or inspect.getfile(fn)
    source = textwrap.dedent("".join(lines))
    try:
        tree = ast.parse(source, filename)
    except SyntaxError as exc:
        raise StoryCompileError(f"Cannot parse source of {fn!r}: {exc}") from exc
    func_node = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == fn.__name__
        ),
        None,
    )
    if func_node is None:
        raise StoryCompileError(f"Could not locate def {fn.__name__} in source.")

    namespace: dict[str, Any] = dict(fn.__globals__)
    if fn.__closure__:
        for name, cell in zip(fn.__code__.co_freevars, fn.__closure__):
            try:
                namespace[name] = cell.cell_contents
            except ValueError:
                pass
    if extra_locals:
        # Story dialogue is written as annotations; Python never evaluates
        # local annotations, so variables only referenced inside one (e.g. an
        # f-string in a nested story) are not captured in fn.__closure__.
        # The decorator captured the defining frame's locals instead.
        for name, value in extra_locals.items():
            namespace.setdefault(name, value)
    func_node.decorator_list = []
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            cast(Any, child)._story_parent = parent
    local_names = _assigned_names(func_node)
    lowered = _LowerStory(namespace, local_names).visit(tree)
    ast.fix_missing_locations(lowered)
    ast.increment_lineno(lowered, start_lineno - 1)
    code = compile(lowered, filename, "exec")
    exec(code, namespace)  # noqa: S102 - executing generated DSL code is the point
    compiled = namespace[fn.__name__]
    setattr(compiled, _IMPL_ATTR, compiled)
    setattr(compiled, _STORY_ATTR, compiled)
    return compiled


def _bind(impl: Callable[..., Any], *bound_args: Any) -> Callable[..., Any]:
    @wraps(impl)
    def bound(*args: Any, **kwargs: Any) -> Any:
        return impl(*bound_args, *args, **kwargs)

    setattr(bound, _STORY_ATTR, bound)
    return bound


def _frame_locals(depth: int) -> dict[str, Any]:
    """Locals of the frame ``depth`` levels above the caller of this helper."""
    frame = inspect.currentframe()
    try:
        for _ in range(depth + 1):
            if frame is None:
                return {}
            frame = frame.f_back
        return dict(frame.f_locals) if frame is not None else {}
    finally:
        del frame


def _transform_story(fn: Any, extra_locals: dict[str, Any] | None) -> Callable[..., Any]:
    if (existing := getattr(fn, _STORY_ATTR, None)) is not None:
        return existing
    if inspect.isfunction(fn):
        return _compile_function(fn, extra_locals)
    if isinstance(fn, MethodType):
        impl = getattr(fn.__func__, _STORY_ATTR, None)
        if impl is None:
            impl = _compile_function(fn.__func__, extra_locals)
        return _bind(impl, fn.__self__)
    if callable(fn):
        call = type(fn).__call__
        impl = getattr(call, _STORY_ATTR, None)
        if impl is None:
            impl = _compile_function(call, extra_locals)
        return _bind(impl, fn)
    raise StoryCompileError(
        f"{fn!r} is not a story: expected a function, method or callable object."
    )


def transform_story(fn: Any) -> Callable[..., Any]:
    """Return a compiled story callable for a function, method or callable."""
    return _transform_story(fn, _frame_locals(1))


def story(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator: compile a story function and register it as callable by name."""
    compiled = _transform_story(fn, _frame_locals(1))
    setattr(compiled, _STORY_ATTR, compiled)
    setattr(compiled, _IMPL_ATTR, getattr(fn, _IMPL_ATTR, compiled))
    return compiled


def cutscene(arg: Any = None) -> Any:
    """Decorate a story with cinematic letterbox bars before and after.

    Usable as ``@cutscene`` or ``@cutscene(CutsceneConfig(...))``.
    """
    extra_locals = _frame_locals(1)
    if arg is None or isinstance(arg, CutsceneConfig):
        cfg = arg

        def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
            return _wrap_cutscene(fn, cfg, extra_locals)

        return decorate
    return _wrap_cutscene(arg, None, extra_locals)


def _wrap_cutscene(
    fn: Callable[..., Any],
    cfg: CutsceneConfig | None,
    extra_locals: dict[str, Any] | None = None,
) -> Callable[..., Any]:
    compiled = _transform_story(fn, extra_locals)

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Generator[Effect, Any, Any]:
        active = cfg or CutsceneConfig()
        yield Letterbox(True, active)
        result = yield from compiled(*args, **kwargs)
        yield Letterbox(False, active)
        return result

    setattr(wrapper, _STORY_ATTR, wrapper)
    return wrapper


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


class StoryRunner:
    """Drives a compiled story generator and its current effect."""

    def __init__(self, story_fn: Callable[..., Any], args: tuple[Any, ...]) -> None:
        self.story_fn = story_fn
        self.effect: Effect | None = None
        self._finished = False
        self._return_value: Any = None
        result = story_fn(*args)
        if isinstance(result, GeneratorType):
            self._gen: Generator[Effect, Any, Any] | None = result
        else:
            self._gen = None
            self._finished = True
            self._return_value = result

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def result(self) -> Any:
        return self._return_value

    def start(self, scene: MapScene) -> None:
        if self._gen is not None and not self._finished:
            self._advance(None, scene)

    def _advance(self, value: Any, scene: MapScene) -> None:
        assert self._gen is not None
        try:
            effect = self._gen.send(value)
        except StopIteration as stop:
            self._finished = True
            self._return_value = stop.value
            self.effect = None
            return
        if not isinstance(effect, Effect):
            raise TypeError(
                f"Story {getattr(self.story_fn, '__name__', self.story_fn)!r} "
                f"yielded {effect!r}; stories may only yield Effect objects. "
                "Use bare command calls (e.g. `wait(1)`), dialogue syntax "
                "(`npc: \"...\"`) or `yield effect`."
            )
        self.effect = effect
        effect.start(scene)

    def update(self, dt: float, scene: MapScene) -> None:
        if self._finished or self.effect is None:
            return
        if self.effect.update(dt, scene):
            result = self.effect.result
            self.effect = None
            self._advance(result, scene)

    def handle(self, event: InputEvent, scene: MapScene) -> bool:
        if self._finished or self.effect is None:
            return False
        return self.effect.handle(event, scene)

    def draw(self, canvas: Canvas, scene: MapScene) -> None:
        if self.effect is not None:
            self.effect.draw(canvas, scene)
