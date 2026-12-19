"""Tiled maps, map specs, map transitions and the playable :class:`MapScene`.

A :class:`MapSpec` is immutable authoring data (TMX path, player, NPCs,
moves, music). Building it once produces a mutable :class:`MapScene` that
owns a cached :class:`TileMap`, runtime characters, the active story runner
and the player's pressed keys.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

from nextrpg import gpu
from nextrpg.audio import MusicSpec
from nextrpg.character import (
    Character,
    EventSpec,
    NpcEventStartMode,
    NpcSpec,
    PathWalk,
    Player,
    PlayerSpec,
)
from nextrpg.config import Config, MapConfig
from nextrpg.drawing import Canvas, Drawing, StaticCharacterDrawing
from nextrpg.engine import Scene, World
from nextrpg.geometry import (
    Direction,
    Rect,
    Size,
    Vec2,
    clamp,
    point_in_polygon,
    polygon_intersects_rect,
)
from nextrpg.input import InputEvent, KeyDown, KeyUp, is_key
from nextrpg.story import DISMISS_EVENT, Say, StoryRunner
from nextrpg.tmx import TiledMap, TiledObject, load_tmx
from nextrpg.widgets import MenuOverlay

logger = logging.getLogger("nextrpg.map")


# ---------------------------------------------------------------------------
# Tile map
# ---------------------------------------------------------------------------


def _ms_to_seconds(duration: float) -> float:
    return duration / 1000.0


def _classify_layer(cls_or_name: str, layer_name: str, cfg: Any) -> str | None:
    """Map a Tiled layer to background / foreground / above (or None).

    The layer's custom class wins; otherwise the name is matched exactly and
    then by substring. Foreground is checked before background because
    ``"background" in "foreground"``.
    """
    kinds = (
        (cfg.background_layer, "background"),
        (cfg.foreground_layer, "foreground"),
        (cfg.above_layer, "above"),
    )
    for key, kind in kinds:
        if cls_or_name == key:
            return kind
    for key, kind in kinds:
        if layer_name == key:
            return kind
    for key, kind in (
        (cfg.foreground_layer, "foreground"),
        (cfg.above_layer, "above"),
        (cfg.background_layer, "background"),
    ):
        if key and key in layer_name:
            return kind
    return None


@dataclass(frozen=True)
class _TileGraphic:
    static: Drawing | None = None
    frames: tuple[Drawing, ...] = ()
    durations: tuple[float, ...] = ()
    total: float = 0.0

    def __post_init__(self) -> None:
        if self.frames and self.total <= 0:
            object.__setattr__(self, "total", sum(self.durations))

    def drawing_at(self, time: float) -> Drawing | None:
        if not self.frames:
            return self.static
        total = self.total
        if total <= 0:
            return self.frames[0]
        t = time % total
        acc = 0.0
        for frame, duration in zip(self.frames, self.durations):
            acc += duration
            if t < acc:
                return frame
        return self.frames[-1]


class _TileSprite:
    """A single tile sprite with cached world bounds for culling/y-sorting."""

    __slots__ = ("bottom", "graphic", "left", "pos", "right", "surface", "top")

    def __init__(self, pos: Vec2, graphic: _TileGraphic) -> None:
        self.pos = pos
        self.graphic = graphic
        first = graphic.static or graphic.frames[0]
        self.top = pos.y
        self.bottom = pos.y + first.height
        self.left = pos.x
        self.right = pos.x + first.width
        # Static tiles blit their surface directly; animated ones pick a frame.
        self.surface = graphic.static.surface if graphic.static is not None else None

    def draw(self, canvas: Canvas, offset: Vec2, time: float) -> None:
        surface = self.surface
        if surface is None:
            drawing = self.graphic.drawing_at(time)
            if drawing is None:
                return
            surface = drawing.surface
        canvas.blit(surface, self.pos + offset)


@dataclass
class _BackgroundLayer:
    surface: gpu.Surface | None
    animated: list[_TileSprite]


class TileMap:
    """Parsed TMX: baked tile layers, y-sortable tiles, objects, collisions."""

    def __init__(self, path: Path | str, config: MapConfig | None = None) -> None:
        self.path = Path(path)
        resolved = self.path.resolve()
        tmx = load_tmx(str(resolved), resolved.stat().st_mtime)
        self.tmx: TiledMap = tmx
        self.tile_width = tmx.tilewidth
        self.tile_height = tmx.tileheight
        self.width = float(tmx.width * tmx.tilewidth)
        self.height = float(tmx.height * tmx.tileheight)
        self.config = config or MapConfig()
        cfg = self.config

        self._objects: dict[str, TiledObject] = {}
        self._groups: dict[str, list[TiledObject]] = {}
        for group in tmx.objectgroups:
            group_name = getattr(group, "name", None)
            if not isinstance(group_name, str):
                continue
            items = list(group)
            self._groups[group_name] = items
            for obj in items:
                obj_name = getattr(obj, "name", "")
                if isinstance(obj_name, str) and obj_name:
                    self._objects[obj_name] = obj

        images = cast(Sequence[Any], tmx.images)
        graphics: dict[int, _TileGraphic] = {}

        def graphic_for(gid: int) -> _TileGraphic:
            if gid not in graphics:
                props = tmx.tile_properties.get(gid, {})
                frames = props.get("frames") or []
                if frames:
                    drawings = tuple(Drawing(images[f.gid]) for f in frames)
                    durations = tuple(_ms_to_seconds(f.duration) for f in frames)
                    graphics[gid] = _TileGraphic(frames=drawings, durations=durations)
                else:
                    graphics[gid] = _TileGraphic(static=Drawing(images[gid]))
            return graphics[gid]

        self.background_layers: list[_BackgroundLayer] = []
        self.foreground_tiles: list[_TileSprite] = []
        self.above_tiles: list[_TileSprite] = []
        collisions: list[Rect | tuple[Vec2, ...]] = []

        layers = cast(Sequence[Any], tmx.layers)
        for index in cast(Iterable[int], tmx.visible_tile_layers):
            layer = layers[index]
            if not hasattr(layer, "data"):
                continue
            cls_or_name = getattr(layer, "class", None) or ""
            layer_name = layer.name
            offset = Vec2(
                float(getattr(layer, "offsetx", 0) or 0),
                float(getattr(layer, "offsety", 0) or 0),
            )
            kind = _classify_layer(cls_or_name, layer_name, cfg)

            static_tiles: list[tuple[Vec2, Drawing]] = []
            animated_tiles: list[_TileSprite] = []
            for row, row_data in enumerate(layer.data):
                for col, gid in enumerate(row_data):
                    if not gid:
                        continue
                    pos = Vec2(col * self.tile_width, row * self.tile_height) + offset
                    props = tmx.tile_properties.get(gid, {})
                    for collider in props.get("colliders", ()):
                        collisions.append(self._collider_shape(collider, col, row))
                    if kind is None:
                        continue
                    graphic = graphic_for(gid)
                    if kind == "background":
                        if graphic.frames:
                            animated_tiles.append(_TileSprite(pos, graphic))
                        else:
                            static_tiles.append((pos, graphic.static))  # type: ignore[arg-type]
                    else:
                        sprite = _TileSprite(pos, graphic)
                        if kind == "foreground":
                            self.foreground_tiles.append(sprite)
                        else:
                            self.above_tiles.append(sprite)
            if kind == "background":
                if static_tiles:
                    surface = gpu.Surface((int(self.width), int(self.height)))
                    gpu.clear(surface, (0, 0, 0, 0))
                    tile_canvas = Canvas(surface)
                    for pos, drawing in static_tiles:
                        drawing.blit(tile_canvas, pos)
                else:
                    surface = None
                self.background_layers.append(_BackgroundLayer(surface, animated_tiles))

        collision_key = cfg.collision_layer
        for group in tmx.objectgroups:
            group_cls = getattr(group, "class", None) or ""
            if group_cls == collision_key or collision_key in (group.name or ""):
                for obj in group:
                    shape = self._object_shape(obj)
                    if shape is not None:
                        collisions.append(shape)
        self.collisions: tuple[Rect | tuple[Vec2, ...], ...] = tuple(collisions)

        # Foreground tiles sorted by bottom edge for efficient merging.
        self.foreground_tiles.sort(key=lambda s: s.bottom)

    # -- objects --------------------------------------------------------
    def get_object(self, name: str) -> TiledObject:
        try:
            return self._objects[name]
        except KeyError as exc:
            raise KeyError(
                f"No Tiled object named {name!r} in {str(self.path)!r}."
            ) from exc

    def has_object(self, name: str) -> bool:
        return name in self._objects

    def objects_in(self, group_name: str) -> list[TiledObject]:
        return list(self._groups.get(group_name, ()))

    def object_point(self, name_or_object: str | TiledObject) -> Vec2:
        """Feet (bottom-center) position of a character-like object."""
        obj = (
            self.get_object(name_or_object)
            if isinstance(name_or_object, str)
            else name_or_object
        )
        if getattr(obj, "image", None) is not None or getattr(obj, "gid", None):
            return Vec2(obj.x + (obj.width or 0) / 2, obj.y + (obj.height or 0))
        if getattr(obj, "points", None):
            first = obj.points[0]
            return Vec2(first.x, first.y)
        return Vec2(obj.x, obj.y)

    def object_shape(self, name_or_object: str | TiledObject) -> Rect | tuple[Vec2, ...]:
        obj = (
            self.get_object(name_or_object)
            if isinstance(name_or_object, str)
            else name_or_object
        )
        shape = self._object_shape(obj)
        if shape is None:
            raise ValueError(
                f"Object {getattr(obj, 'name', obj)!r} in {self.path} has no "
                "polygon or rectangle geometry."
            )
        return shape

    @staticmethod
    def _object_shape(obj: TiledObject) -> Rect | tuple[Vec2, ...] | None:
        points = getattr(obj, "points", None)
        if points:
            return tuple(Vec2(p.x, p.y) for p in points)
        if obj.width and obj.height and not (
            getattr(obj, "image", None) is not None or getattr(obj, "gid", None)
        ):
            return Rect(obj.x, obj.y, obj.width, obj.height)
        return None

    def _collider_shape(
        self, collider: TiledObject, col: int, row: int
    ) -> Rect | tuple[Vec2, ...]:
        shift = Vec2(col * self.tile_width, row * self.tile_height)
        points = getattr(collider, "points", None)
        if points:
            return tuple(Vec2(p.x, p.y) + shift for p in points)
        return Rect(
            collider.x + shift.x,
            collider.y + shift.y,
            collider.width,
            collider.height,
        )


@lru_cache(maxsize=16)
def _load_tilemap_cached(path: str, mtime: float, config: MapConfig) -> TileMap:
    return TileMap(Path(path), config)


def load_tilemap(path: Path | str, config: MapConfig | None = None) -> TileMap:
    """Load (and cache) the parsed tile map for ``path``."""
    resolved = Path(path).resolve()
    return _load_tilemap_cached(
        str(resolved), resolved.stat().st_mtime, config or MapConfig()
    )


def clear_tilemap_cache() -> None:
    """Drop cached parsed tile maps (see :func:`nextrpg.clear_caches`)."""
    _load_tilemap_cached.cache_clear()


# ---------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MapMove:
    """Transition triggered by stepping into ``from_object`` of this map.

    ``to_object`` names the spawn object in the target map.
    """

    to_object: str
    from_object: str
    to_map: MapFactory


@dataclass(frozen=True)
class MapSpec:
    tmx: Path | str
    player: PlayerSpec
    move: MapMove | tuple[MapMove, ...] = ()
    npc: NpcSpec | tuple[NpcSpec, ...] = ()
    music: MusicSpec | None = None
    map_id: str | None = None

    @property
    def moves(self) -> tuple[MapMove, ...]:
        return self.move if isinstance(self.move, tuple) else (self.move,) if self.move else ()

    @property
    def npcs(self) -> tuple[NpcSpec, ...]:
        return self.npc if isinstance(self.npc, tuple) else (self.npc,) if self.npc else ()

    def build(self, config: Config | None = None) -> MapScene:
        return MapScene(self, config=config)


@dataclass(frozen=True)
class MapFactory:
    """Callable map factory tagged with a stable id (used in saves)."""

    map_id: str
    fn: Callable[[PlayerSpec, Any], MapSpec]

    def __call__(self, player: PlayerSpec, state: Any) -> MapSpec:
        spec = self.fn(player, state)
        if spec.map_id is None:
            spec = replace(spec, map_id=self.map_id)
        return spec

    @property
    def __name__(self) -> str:
        return getattr(self.fn, "__name__", self.map_id)


def map_scene(map_id: str) -> Callable[[Callable[[PlayerSpec, Any], MapSpec]], MapFactory]:
    """Tag a map factory with a stable id: ``@map_scene("exterior")``.

    The decorator returns the :class:`MapFactory` (it does not register it in
    any global table). Pass the factories to ``Game(..., maps=(...))`` or
    ``World(..., maps=(...))`` so save files can find them by ``map_id``.
    """
    if not map_id:
        raise ValueError("Map id must be a non-empty string.")

    def decorate(fn: Callable[[PlayerSpec, Any], MapSpec]) -> MapFactory:
        return MapFactory(map_id, fn)

    return decorate


# ---------------------------------------------------------------------------
# Map scene
# ---------------------------------------------------------------------------


def _collision_rect_at(character: Character, pos: Vec2) -> Rect:
    cfg = character.cfg
    size = character.drawing_size
    width = size.width * cfg.bounding_width_ratio
    height = size.height * cfg.bounding_height_ratio
    return Rect(pos.x - width / 2, pos.y - height - 2, width, height)


def _shape_blocks_rect(shape: Rect | tuple[Vec2, ...], rect: Rect) -> bool:
    if isinstance(shape, Rect):
        return shape.intersects(rect)
    return polygon_intersects_rect(shape, rect)


def _flatten_keys(*keys: Any) -> set[int]:
    result: set[int] = set()
    for item in keys:
        if isinstance(item, (tuple, list, set, frozenset)):
            result.update(item)
        else:
            result.add(item)
    return result


class MapScene(Scene):
    """The playable map: characters, events, moves, camera and menu."""

    def __init__(self, spec: MapSpec, config: Config | None = None) -> None:
        self.spec = spec
        # ``enter(world)`` adopts the world's config; a directly built scene
        # falls back to a default Config.
        self.config = config or Config()
        self._view_size: Size | None = None
        self.map = load_tilemap(spec.tmx, self.config.map)
        self.player: Player = self._init_player(spec.player)
        self.npcs: list[Character] = [self._init_npc(npc) for npc in spec.npcs]
        self.runner: StoryRunner | None = None
        self.active_npc: Character | None = None
        self.focus_npc: Character | None = None
        self.pressed_keys: list[int] = []
        self._collide_latch: set[str] = set()
        self._finished_move: MapMove | None = None
        self._letterbox: Any = None

    # -- construction ---------------------------------------------------
    def _init_player(self, spec: PlayerSpec) -> Player:
        position = spec.coordinate_override
        if position is None:
            position = self.map.object_point(spec.unique_name)
        return Player(
            spec,
            position,
            spec.character_drawing,
            direction=spec.direction,
            config=self.config.character,
        )

    def _init_npc(self, spec: NpcSpec) -> Character:
        name = spec.unique_name
        event_spec = spec.event_spec()
        if not self.map.has_object(name):
            raise KeyError(
                f"NPC {name!r} has no object in {self.map.path}. Add an object "
                "with that name to a Tiled object layer."
            )
        obj = self.map.get_object(name)
        points = getattr(obj, "points", None)
        image = getattr(obj, "image", None)

        # Walking NPC: explicit drawing + closed polygon path.
        if spec.character_drawing is not None and points and getattr(obj, "closed", False) and image is None:
            path_points = tuple(Vec2(p.x, p.y) for p in points)
            character = Character(
                spec,
                path_points[0],
                spec.character_drawing,
                config=self.config.character,
            )
            character.path = PathWalk(path_points)
            character.event = event_spec
            return character

        # Trigger area without a drawing: polygon or rectangle.
        if spec.character_drawing is None and image is None and (
            points or (obj.width and obj.height)
        ):
            point = Vec2(points[0].x, points[0].y) if points else Vec2(obj.x, obj.y)
            character = Character(spec, point, None, config=self.config.character)
            if points:
                character.trigger_polygon = tuple(Vec2(p.x, p.y) for p in points)
            else:
                character.trigger_rect = Rect(obj.x, obj.y, obj.width, obj.height)
            character.event = event_spec
            character.blocking = False
            return character

        # Tile object placed in Tiled: its image becomes the sprite.
        if image is not None:
            position = Vec2(obj.x + obj.width / 2, obj.y + obj.height)
            drawing = StaticCharacterDrawing(Drawing(image))
            character = Character(
                spec, position, drawing, config=self.config.character
            )
            character.event = event_spec
            return character

        # Point object: explicit drawing required.
        if spec.character_drawing is None:
            raise ValueError(
                f"NPC {name!r} is a point object in {self.map.path}; give it a "
                "character_drawing or use a tile object / polygon instead."
            )
        character = Character(
            spec,
            Vec2(obj.x, obj.y),
            spec.character_drawing,
            config=self.config.character,
        )
        character.event = event_spec
        return character

    def reset_player(self, spec: PlayerSpec) -> None:
        """Reposition the player when this cached map is entered again."""
        self.player = self._init_player(spec)
        self.runner = None
        self.active_npc = None
        self.focus_npc = None
        self.pressed_keys.clear()
        self._collide_latch.clear()
        self._finished_move = None
        self._letterbox = None

    # -- scene lifecycle ------------------------------------------------
    def enter(self, world: World) -> None:
        self.config = world.config
        self._view_size = world.config.window.size
        for character in (self.player, *self.npcs):
            character.config = world.config.character
        world.audio.play_music(self.spec.music)
        world.log(f"Entered map {self.spec.map_id or self.map.path.name}")

    def stop_player(self) -> None:
        self.pressed_keys.clear()
        self.player.stop()

    def say(self, message: Any, *options: Any) -> Say:
        """Create a scene-level dialogue bubble (no speaker, centered)."""
        return Say(None, message, options)

    # -- input ----------------------------------------------------------
    def handle(self, event: InputEvent, world: World) -> None:
        if self.runner is not None:
            self.runner.handle(event, self)
            return
        keys = world.config.keys
        if isinstance(event, KeyDown):
            if event.repeat:
                return
            if is_key(event, keys.confirm):
                self._try_start_confirm_event(world)
                return
            if is_key(event, keys.menu) and world.config.menu is not None:
                self.stop_player()
                world.push_scene(
                    MenuOverlay(self, world.config.menu, world.config.text)
                )
                return
            if event.key in self._movement_keys():
                if event.key in self.pressed_keys:
                    self.pressed_keys.remove(event.key)
                self.pressed_keys.append(event.key)
        elif isinstance(event, KeyUp) and event.key in self.pressed_keys:
            self.pressed_keys.remove(event.key)

    def _movement_keys(self) -> set[int]:
        keys = self.config.keys
        return _flatten_keys(keys.left, keys.right, keys.up, keys.down)

    def _axis_intent(self, negative: Any, positive: Any) -> int:
        """Most recently pressed key gives the sign along one axis."""
        neg = _flatten_keys(negative)
        pos = _flatten_keys(positive)
        for code in reversed(self.pressed_keys):
            if code in neg:
                return -1
            if code in pos:
                return 1
        return 0

    def _held_direction(self) -> Direction | None:
        keys = self.config.keys
        dx = self._axis_intent(keys.left, keys.right)
        dy = self._axis_intent(keys.up, keys.down)
        return Direction.from_delta(dx, dy)

    # -- events ---------------------------------------------------------
    def _find_confirm_target(self) -> Character | None:
        player = self.player
        best: Character | None = None
        best_forward = float("inf")
        direction = player.direction
        for npc in self.npcs:
            if (
                npc.event is None
                or not npc.restart_event
                or (npc.drawing is not None and not npc.visible)
                or npc.event.start_mode is not NpcEventStartMode.CONFIRM
            ):
                continue
            if npc.drawing is None:
                if npc.trigger_contains(player.pos):
                    return npc
                continue
            dx = npc.pos.x - player.pos.x
            dy = npc.pos.y - player.pos.y
            lateral_tolerance = 34.0
            reach = 68.0
            # Project the player->NPC vector onto the facing direction (unit
            # vector, works for diagonals too) and its perpendicular.
            step = direction.delta
            forward = dx * step.x + dy * step.y
            lateral = abs(dx * step.y - dy * step.x)
            if (
                0 < forward <= reach
                and lateral <= lateral_tolerance
                and forward < best_forward
            ):
                best, best_forward = npc, forward
        return best

    def _try_start_confirm_event(self, world: World) -> None:
        target = self._find_confirm_target()
        if target is not None:
            self._start_event(target, world)

    def _npc_touches_player(self, npc: Character) -> bool:
        if npc.trigger_polygon is not None:
            feet = self.player.pos
            chest = Vec2(feet.x, feet.y - self.player.drawing_size.height * 0.3)
            return point_in_polygon(feet, npc.trigger_polygon) or point_in_polygon(
                chest, npc.trigger_polygon
            )
        if npc.trigger_rect is not None:
            player_rect = self.player.collision_rect or self.player.sprite_rect
            return npc.trigger_rect.intersects(player_rect)
        npc_rect = npc.collision_rect
        collision_rect = self.player.collision_rect
        return (
            npc_rect is not None
            and collision_rect is not None
            and npc_rect.intersects(collision_rect)
        )

    def _check_collide_events(self, world: World) -> None:
        current: set[str] = set()
        for npc in self.npcs:
            if (
                npc.event is None
                or not npc.restart_event
                or (npc.drawing is not None and not npc.visible)
                or npc.event.start_mode is not NpcEventStartMode.COLLIDE
            ):
                continue
            if self._npc_touches_player(npc):
                current.add(npc.unique_name)
                if npc.unique_name not in self._collide_latch:
                    self._collide_latch.add(npc.unique_name)
                    self._start_event(npc, world)
                    return
        self._collide_latch = current

    def _start_event(self, npc: Character, world: World) -> None:
        spec = npc.event
        if spec is None:
            return
        self.stop_player()
        self.focus_npc = None
        npc.face(self.player.pos)
        self.player.face(npc.pos)
        self.active_npc = npc
        runner = StoryRunner(
            spec.compiled, (self.player, npc, self, world.state)
        )
        self.runner = runner
        story_name = getattr(spec.story, "__name__", type(spec.story).__name__)
        world.log(f"Event {story_name} with {npc.name} started")
        runner.start(self)
        if runner.finished:
            self._complete_event(world)

    def _complete_event(self, world: World) -> None:
        runner = self.runner
        npc = self.active_npc
        self.runner = None
        self.active_npc = None
        if runner is None:
            return
        result = runner.result
        if npc is None:
            return
        if result is DISMISS_EVENT:
            npc.restart_event = False
            world.log(f"Event with {npc.name} dismissed")
        elif isinstance(result, EventSpec):
            npc.event = result
        elif result is not None and callable(result) and result is not npc.event:
            npc.set_event(result)

    # -- movement & transitions ----------------------------------------
    def _can_stand(self, position: Vec2) -> bool:
        rect = _collision_rect_at(self.player, position)
        for shape in self.map.collisions:
            if _shape_blocks_rect(shape, rect):
                return False
        for npc in self.npcs:
            if not npc.blocking or not npc.visible:
                continue
            npc_rect = npc.collision_rect
            if npc_rect is not None and npc_rect.intersects(rect):
                return False
        return True

    def _update_player_movement(self, dt: float) -> None:
        direction = self._held_direction()
        if direction is None:
            self.player.stop()
            return
        self.player.move(direction, dt, self._can_stand)

    def _trigger_move(self, move: MapMove, world: World) -> None:
        current_id = self.spec.map_id or str(self.spec.tmx)
        world.map_cache[current_id] = self

        def factory(w: World) -> Scene:
            player_spec = self.player.spec.with_position(
                self.player.pos, self.player.direction
            )
            target_spec = move.to_map(player_spec, w.state)
            target_map = load_tilemap(target_spec.tmx, w.config.map)
            spawn = target_map.object_point(move.to_object)
            target_player = target_spec.player.with_position(
                spawn, self.player.direction
            )
            target_spec = replace(target_spec, player=target_player)
            key = target_spec.map_id or str(target_spec.tmx)
            if (cached := w.map_cache.get(key)) is not None and isinstance(cached, MapScene):
                cached.reset_player(target_player)
                return cached
            return target_spec.build(w.config)

        world.go(factory, keep_maps=True)

    def _check_map_moves(self, world: World) -> None:
        player_rect = self.player.sprite_rect
        for move in self.spec.moves:
            if not self.map.has_object(move.from_object):
                raise KeyError(
                    f"MapMove trigger {move.from_object!r} not found in {self.map.path}."
                )
            shape = self.map.object_shape(move.from_object)
            if isinstance(shape, Rect):
                hit = shape.intersects(player_rect)
            else:
                hit = polygon_intersects_rect(shape, player_rect)
            if hit:
                self._trigger_move(move, world)
                return

    # -- camera & geometry ---------------------------------------------
    @property
    def camera_offset(self) -> Vec2:
        screen = self._view_size or self.config.window.size
        center = self.player.pos + Vec2(0, -self.player.drawing_size.height / 2)

        def axis(point: float, view: float, world_len: float) -> float:
            if world_len <= view:
                return (view - world_len) / 2
            return clamp(view / 2 - point, view - world_len, 0.0)

        return Vec2(
            axis(center.x, screen.width, self.map.width),
            axis(center.y, screen.height, self.map.height),
        )

    def screen_rect_of(self, character: Character) -> Rect:
        return character.screen_rect(self.camera_offset)

    # -- update / draw --------------------------------------------------
    def update(self, dt: float, world: World) -> None:
        if self.runner is not None:
            for npc in self.npcs:
                if npc.path is not None:
                    npc.update_path(dt)
            self.runner.update(dt, self)
            if self.runner.finished:
                self._complete_event(world)
            return
        self._update_player_movement(dt)
        for npc in self.npcs:
            if npc.path is not None:
                npc.update_path(dt)
        self.focus_npc = self._find_confirm_target()
        self._check_map_moves(world)
        if self.runner is None:
            self._check_collide_events(world)

    def draw(self, canvas: Canvas, world: World) -> None:
        self._view_size = canvas.size
        offset = self.camera_offset
        time = world.time
        screen_w, screen_h = canvas.size.width, canvas.size.height
        pos_x, pos_y = round(offset.x), round(offset.y)
        view_left = -offset.x - 2.0
        view_top = -offset.y - 2.0
        view_right = view_left + screen_w + 4.0
        view_bottom = view_top + screen_h + 4.0

        for layer in self.map.background_layers:
            surface = layer.surface
            if surface is not None:
                bw, bh = surface.get_size()
                x0 = max(0, -pos_x)
                y0 = max(0, -pos_y)
                x1 = min(bw, screen_w - pos_x)
                y1 = min(bh, screen_h - pos_y)
                if x1 > x0 and y1 > y0:
                    # ``area`` selects the visible source region; the blit
                    # destination is the screen position of that region's
                    # top-left corner.
                    canvas.blit(
                        surface,
                        Vec2(pos_x + x0, pos_y + y0),
                        area=Rect(x0, y0, x1 - x0, y1 - y0),
                    )
            for tile in layer.animated:
                if (
                    tile.right > view_left
                    and tile.left < view_right
                    and tile.bottom > view_top
                    and tile.top < view_bottom
                ):
                    tile.draw(canvas, offset, time)

        # Y-sorted draw: merge the pre-sorted foreground tile list with the
        # (handful of) visible characters instead of re-sorting every frame.
        tiles = self.map.foreground_tiles
        characters = [c for c in (self.player, *self.npcs) if c.visible]
        if len(characters) > 1:
            characters.sort(key=lambda c: c.pos.y)
        i = j = 0
        n_tiles = len(tiles)
        n_chars = len(characters)
        while i < n_tiles and j < n_chars:
            tile = tiles[i]
            if tile.bottom <= characters[j].pos.y:
                if (
                    tile.right > view_left
                    and tile.left < view_right
                    and tile.bottom > view_top
                    and tile.top < view_bottom
                ):
                    tile.draw(canvas, offset, time)
                i += 1
            else:
                characters[j].draw(canvas, offset)
                j += 1
        while i < n_tiles:
            tile = tiles[i]
            if (
                tile.right > view_left
                and tile.left < view_right
                and tile.bottom > view_top
                and tile.top < view_bottom
            ):
                tile.draw(canvas, offset, time)
            i += 1
        while j < n_chars:
            characters[j].draw(canvas, offset)
            j += 1
        for sprite in self.map.above_tiles:
            if (
                sprite.right > view_left
                and sprite.left < view_right
                and sprite.bottom > view_top
                and sprite.top < view_bottom
            ):
                sprite.draw(canvas, offset, time)

        if world.debug_enabled:
            self._draw_debug(canvas, offset, world)
        if self.runner is not None:
            self.runner.draw(canvas, self)
        if self._letterbox is not None and (
            self.runner is None or self.runner.effect is not self._letterbox
        ):
            self._letterbox._draw_bars(canvas, self)

    def _draw_debug(self, canvas: Canvas, offset: Vec2, world: World) -> None:
        debug = world.config.debug
        for shape in self.map.collisions:
            if isinstance(shape, Rect):
                canvas.rect(shape.moved(offset), debug.collision_color)
            else:
                canvas.polygon([p + offset for p in shape], debug.collision_color)
        for move in self.spec.moves:
            shape = self.map.object_shape(move.from_object)
            if isinstance(shape, Rect):
                canvas.rect(shape.moved(offset), debug.move_color)
            else:
                canvas.polygon([p + offset for p in shape], debug.move_color)
        for npc in self.npcs:
            if npc.trigger_polygon is not None:
                canvas.polygon([p + offset for p in npc.trigger_polygon], debug.trigger_color)
            elif npc.trigger_rect is not None:
                canvas.rect(npc.trigger_rect.moved(offset), debug.trigger_color)
            if npc.collision_rect is not None:
                canvas.rect(npc.collision_rect.moved(offset), debug.collision_color)
        if self.player.collision_rect is not None:
            canvas.rect(self.player.collision_rect.moved(offset), debug.interact_color)
        if self.focus_npc is not None and self.focus_npc.collision_rect is not None:
            canvas.rect(
                self.focus_npc.collision_rect.expanded(4).moved(offset),
                debug.interact_color,
            )
        label_style = world.config.text.with_size(14).with_wrap(None)
        from nextrpg.color import Color
        from nextrpg.drawing import Text

        debug_info = (
            f"{self.spec.map_id or self.map.path.name}  "
            f"player=({self.player.pos.x:.0f},{self.player.pos.y:.0f}) "
            f"cam=({offset.x:.0f},{offset.y:.0f}) facing={self.player.direction.name}"
        )
        Text(debug_info, label_style.with_color(Color(255, 255, 255, 220))).draw(
            canvas,
            Vec2(8, canvas.size.height - 26),
            default_style=label_style,
        )


def center_player(center: Vec2, map_size: Size, screen_size: Size) -> Vec2:
    """Compatibility helper: camera offset centering ``center`` in the view."""
    def axis(point: float, view: float, world_len: float) -> float:
        if world_len <= view:
            return (view - world_len) / 2
        return clamp(view / 2 - point, view - world_len, 0.0)

    return Vec2(
        axis(center.x, screen_size.width, map_size.width),
        axis(center.y, screen_size.height, map_size.height),
    )
