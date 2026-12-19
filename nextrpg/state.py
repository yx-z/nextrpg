"""Mutable game state and the save-game snapshot."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from nextrpg.character import Direction, PlayerSpec
from nextrpg.geometry import Vec2
from nextrpg.items import Inventory
from nextrpg.save import savable

if TYPE_CHECKING:
    from nextrpg.map import MapScene


@savable("nextrpg.game_state")
@dataclass
class GameState:
    """Mutable state that lives across scenes and is written into saves."""

    inventory: Inventory = field(default_factory=Inventory)


@savable("nextrpg.npc_snapshot")
@dataclass
class NpcSnapshot:
    gone: bool = False
    event: Any = None
    pos: list[float] | None = None
    direction: Direction | None = None
    visible: bool | None = None


@savable("nextrpg.game_save", version=1)
@dataclass(frozen=True)
class GameSave:
    """A restorable snapshot of a map scene plus game state."""

    map_id: str
    player: PlayerSpec
    player_position: Vec2
    player_direction: Direction
    state: GameState
    npcs: dict[str, NpcSnapshot] = field(default_factory=dict)

    @classmethod
    def create(cls, scene: MapScene, state: GameState) -> GameSave:
        if scene.spec.map_id is None:
            raise ValueError(
                "Map scene has no map_id. Decorate the map factory with "
                '@map_scene("...") so saves can return to it.'
            )
        player_spec = scene.player.spec.with_position(
            scene.player.pos, scene.player.direction
        )
        npc_snapshots: dict[str, NpcSnapshot] = {}
        for npc in scene.npcs:
            event_state: Any = None
            if npc.event is not None:
                story = npc.event.story
                if hasattr(type(story), "SAVE_ID") and callable(
                    getattr(story, "to_save", None)
                ):
                    event_state = story
            snapshot = NpcSnapshot(
                gone=not npc.restart_event,
                event=event_state,
                pos=[npc.pos.x, npc.pos.y] if npc.path is not None else None,
                direction=npc.direction if npc.path is not None else None,
                visible=npc.visible,
            )
            if (
                snapshot.gone
                or snapshot.event is not None
                or snapshot.pos is not None
                or snapshot.visible is False
            ):
                npc_snapshots[npc.unique_name] = snapshot
        return cls(
            map_id=scene.spec.map_id,
            player=player_spec,
            player_position=scene.player.pos,
            player_direction=scene.player.direction,
            state=state,
            npcs=npc_snapshots,
        )

    def to_save(self) -> dict[str, Any]:
        return {
            "map_id": self.map_id,
            "player": self.player,
            "player_position": [self.player_position.x, self.player_position.y],
            "player_direction": self.player_direction,
            "state": self.state,
            "npcs": self.npcs,
        }

    @classmethod
    def from_save(cls, data: dict[str, Any]) -> GameSave:
        position = data["player_position"]
        return cls(
            map_id=data["map_id"],
            player=data["player"],
            player_position=Vec2(position[0], position[1]),
            player_direction=data["player_direction"],
            state=data["state"],
            npcs={str(k): v for k, v in (data.get("npcs") or {}).items()},
        )

    def restore(
        self,
        config: Any = None,
        *,
        maps: Mapping[str, Any] | None = None,
    ) -> tuple[MapScene, GameState]:
        """Rebuild the saved map scene and return ``(scene, state)``.

        ``maps`` maps ``map_id`` to its :class:`~nextrpg.map.MapFactory`
        (usually ``world.maps``); ``config`` is the :class:`~nextrpg.Config`
        the rebuilt scene should use (usually ``world.config``).
        """
        factory = maps.get(self.map_id) if maps is not None else None
        if factory is None:
            raise KeyError(
                f"Map {self.map_id!r} is not available. Pass its factory in "
                "`maps=` (e.g. the factories given to Game(..., maps=...)); "
                "importing the module that defines it is not enough."
            )
        spec = factory(self.player, self.state)
        spec = replace(
            spec,
            player=spec.player.with_position(
                self.player_position, self.player_direction
            ),
        )
        scene = spec.build(config)
        for npc in scene.npcs:
            snapshot = self.npcs.get(npc.unique_name)
            if snapshot is None:
                continue
            if snapshot.gone:
                npc.restart_event = False
            if snapshot.visible is not None and npc.drawing is not None:
                npc.visible = snapshot.visible
                npc.alpha = 1.0 if snapshot.visible else 0.0
            if snapshot.event is not None:
                npc.set_event(snapshot.event)
            if snapshot.pos is not None:
                npc.pos = Vec2(snapshot.pos[0], snapshot.pos[1])
            if snapshot.direction is not None:
                npc.direction = snapshot.direction
        return scene, self.state
