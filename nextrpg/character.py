"""Character specs (authoring) and runtime characters (mutable)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from math import ceil
from typing import Any

from nextrpg.config import CharacterConfig
from nextrpg.drawing import Canvas, CharacterDrawing, Drawing
from nextrpg.geometry import (
    ORIGIN,
    Anchor,
    Direction,
    Rect,
    Size,
    Vec2,
    point_in_polygon,
)
from nextrpg.save import register_enum, savable
from nextrpg.story import Say

register_enum(Direction, "nextrpg.direction")


class NpcEventStartMode(Enum):
    CONFIRM = auto()
    COLLIDE = auto()


register_enum(NpcEventStartMode, "nextrpg.npc_event_start_mode")


@dataclass(frozen=True)
class EventSpec:
    """An NPC story plus how it is triggered.

    The story is compiled at construction time (failing fast on syntax or
    source problems) and the compiled generator is cached on the spec.
    """

    story: Any
    start_mode: NpcEventStartMode = NpcEventStartMode.CONFIRM
    compiled: Any = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        from nextrpg.story import transform_story

        object.__setattr__(self, "compiled", transform_story(self.story))

    def with_story(self, story: Any) -> EventSpec:
        return EventSpec(story, self.start_mode)


def coerce_event_spec(event: Any) -> EventSpec | None:
    if event is None:
        return None
    if isinstance(event, EventSpec):
        return event
    if callable(event):
        return EventSpec(event)
    raise TypeError(
        f"Event must be an EventSpec or callable story, got {event!r}."
    )


@dataclass(frozen=True, kw_only=True)
class CharacterSpec:
    unique_name: str
    display_name: str | None = None
    avatar: Drawing | None = None
    collide_with_others: bool = True

    @property
    def name(self) -> str:
        return self.display_name or self.unique_name


@savable("nextrpg.player_spec")
@dataclass(frozen=True, kw_only=True)
class PlayerSpec(CharacterSpec):
    character_drawing: CharacterDrawing
    coordinate_override: Vec2 | None = None
    direction: Direction = Direction.DOWN

    def with_position(
        self, position: Vec2, direction: Direction | None = None
    ) -> PlayerSpec:
        return replace(
            self,
            coordinate_override=position,
            direction=direction or self.direction,
        )

    def to_save(self) -> dict[str, Any]:
        return {
            "unique_name": self.unique_name,
            "display_name": self.display_name,
            "avatar": self.avatar,
            "collide_with_others": self.collide_with_others,
            "character_drawing": self.character_drawing,
            "coordinate": (
                list(self.coordinate_override)
                if self.coordinate_override is not None
                else None
            ),
            "direction": self.direction,
        }

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> PlayerSpec:
        coord = data.get("coordinate")
        return cls(
            unique_name=data["unique_name"],
            display_name=data.get("display_name"),
            avatar=data.get("avatar"),
            collide_with_others=data.get("collide_with_others", True),
            character_drawing=data["character_drawing"],
            coordinate_override=Vec2(coord[0], coord[1]) if coord else None,
            direction=data.get("direction", Direction.DOWN),
        )


@dataclass(frozen=True, kw_only=True)
class NpcSpec(CharacterSpec):
    """Authoring description of an NPC.

    ``character_drawing`` may be omitted when the NPC is placed in Tiled
    either as a tile object (its image is used) or as a polygon/rectangle
    area (an invisible trigger zone). ``event`` accepts an :class:`EventSpec`
    or any story callable.
    """

    character_drawing: CharacterDrawing | None = None
    event: EventSpec | Any | None = None

    def event_spec(self) -> EventSpec | None:
        return coerce_event_spec(self.event)


@dataclass(frozen=True)
class PathWalk:
    """Auto-walking NPC state: closed polygon path in world coordinates."""

    points: tuple[Vec2, ...]
    speed_factor: float = 0.7


class Character:
    """Mutable runtime character: position, facing, animation, event state."""

    def __init__(
        self,
        spec: CharacterSpec,
        pos: Vec2,
        drawing: CharacterDrawing | None = None,
        *,
        direction: Direction = Direction.DOWN,
        config: CharacterConfig | None = None,
    ) -> None:
        self.spec = spec
        self.pos = pos
        self.direction = direction
        self.drawing = drawing
        self.config = config
        self.moving = False
        self.walk_time = 0.0
        self.alpha = 1.0
        self.visible = drawing is not None
        self.event: EventSpec | None = None
        self.restart_event = True
        self.path: PathWalk | None = None
        self._path_index = 0
        self.trigger_polygon: tuple[Vec2, ...] | None = None
        self.trigger_rect: Rect | None = None
        self.blocking = drawing is not None and spec.collide_with_others
        self._size_source: CharacterDrawing | None = None
        self._size_value: Size = Size(0, 0)

    # -- identity & geometry -------------------------------------------
    @property
    def name(self) -> str:
        return self.spec.display_name or self.spec.unique_name

    @property
    def unique_name(self) -> str:
        return self.spec.unique_name

    @property
    def cfg(self) -> CharacterConfig:
        return self.config or CharacterConfig()

    @property
    def drawing_size(self) -> Size:
        drawing = self.drawing
        if drawing is None:
            return Size(0, 0)
        # Hot path (drawing, collisions, camera): cache per drawing instance.
        if drawing is not self._size_source:
            self._size_source = drawing
            self._size_value = drawing.size
        return self._size_value

    @property
    def sprite_rect(self) -> Rect:
        """Full sprite rect in world coordinates (feet at ``pos``)."""
        return Rect.from_anchor(Anchor.BOTTOM, self.pos, self.drawing_size)

    @property
    def collision_rect(self) -> Rect | None:
        if self.drawing is None or not self.visible:
            return None
        cfg = self.cfg
        size = self.drawing_size
        width = size.width * cfg.bounding_width_ratio
        height = size.height * cfg.bounding_height_ratio
        return Rect(self.pos.x - width / 2, self.pos.y - height - 2, width, height)

    @property
    def trigger_bbox(self) -> Rect:
        if self.trigger_rect is not None:
            return self.trigger_rect
        if self.trigger_polygon:
            xs = [p.x for p in self.trigger_polygon]
            ys = [p.y for p in self.trigger_polygon]
            return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        if self.drawing is not None:
            rect = self.sprite_rect
            return Rect(rect.x - 6, rect.y - 6, rect.width + 12, rect.height + 12)
        return Rect(self.pos.x, self.pos.y, 0, 0)

    def face(self, point: Vec2) -> None:
        if self.drawing is not None:
            self.direction = Direction.towards(self.pos, point)

    def trigger_contains(self, point: Vec2) -> bool:
        if self.trigger_polygon is not None:
            return point_in_polygon(point, self.trigger_polygon)
        if self.trigger_rect is not None:
            return self.trigger_rect.contains(point)
        return False

    def current_frame(self) -> Drawing | None:
        if self.drawing is None:
            return None
        frames = self.drawing.frames(self.direction)
        if not self.moving:
            return frames[0]
        duration = max(self.cfg.frame_duration, 1e-6)
        index = int(self.walk_time / duration) % len(frames)
        return frames[index]

    def draw(
        self,
        canvas: Canvas,
        offset: Vec2 = ORIGIN,
        *,
        alpha: float | None = None,
    ) -> None:
        if not self.visible or self.drawing is None:
            return
        frame = self.current_frame()
        if frame is None:
            return
        opacity = self.alpha if alpha is None else alpha * self.alpha
        size = self.drawing_size
        canvas.blit(
            frame.surface,
            Vec2(
                self.pos.x + offset.x - size.width / 2,
                self.pos.y + offset.y - size.height,
            ),
            alpha=opacity,
        )

    def screen_rect(self, offset: Vec2) -> Rect:
        return self.sprite_rect.moved(offset)

    # -- movement -------------------------------------------------------
    def move(
        self,
        direction: Direction,
        dt: float,
        can_stand: Callable[[Vec2], bool],
    ) -> bool:
        """Walk in ``direction`` (8-way) for ``dt`` seconds; True if moved.

        Movement is sub-stepped (<= 8 px per check) to avoid tunnelling
        through thin collision shapes at low frame rates. When a diagonal
        step is blocked, each axis is tried on its own so the character
        slides along walls instead of sticking to them.
        """
        self.direction = direction
        total = self.cfg.move_speed * dt
        if total <= 0:
            self.moving = False
            return False
        steps = max(1, ceil(total / 8.0))
        step = total / steps
        delta = direction.delta * step
        moved = False
        for _ in range(steps):
            candidate = self.pos + delta
            if can_stand(candidate):
                self.pos = candidate
                moved = True
                self.walk_time += dt / steps
                continue
            if direction.is_diagonal:
                slid = False
                for axis_delta in (Vec2(delta.x, 0.0), Vec2(0.0, delta.y)):
                    axis_candidate = self.pos + axis_delta
                    if can_stand(axis_candidate):
                        self.pos = axis_candidate
                        moved = True
                        slid = True
                        self.walk_time += dt / steps
                        break
                if slid:
                    continue
            break
        self.moving = moved
        if not moved:
            self.walk_time = 0.0
        return moved

    def update_path(self, dt: float) -> None:
        """Advance an NPC walking a looping polygon path."""
        if self.path is None or not self.path.points:
            return
        self.moving = True
        self.walk_time += dt
        remaining = self.cfg.move_speed * self.path.speed_factor * dt
        points = self.path.points
        guard = 0
        while remaining > 0 and guard < 8:
            guard += 1
            target = points[self._path_index % len(points)]
            delta = target - self.pos
            distance = delta.length
            if distance < 0.5:
                self._path_index = (self._path_index + 1) % len(points)
                continue
            self.direction = Direction.towards(self.pos, target)
            if distance <= remaining:
                self.pos = target
                remaining -= distance
                self._path_index = (self._path_index + 1) % len(points)
            else:
                self.pos = self.pos + delta * (remaining / distance)
                remaining = 0

    def say(self, message: Any, *options: Any) -> Say:
        """Create a dialogue bubble spoken by this character."""
        return Say(self, message, options)

    def set_event(self, story: Any) -> None:
        """Replace the story of this NPC, keeping its trigger mode."""
        mode = self.event.start_mode if self.event is not None else NpcEventStartMode.CONFIRM
        self.event = EventSpec(story, mode)

    def stop(self) -> None:
        self.moving = False
        self.walk_time = 0.0


class Player(Character):
    """The controllable character; its spec is always a :class:`PlayerSpec`."""

    spec: PlayerSpec
