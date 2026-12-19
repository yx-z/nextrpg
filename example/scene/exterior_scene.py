# mypy: ignore-errors
# pyright: reportRedeclaration=false, reportInvalidTypeForm=false, reportGeneralTypeIssues=false, reportUndefinedVariable=false
"""The exterior map: an item pickup and the entrance to the interior."""

from typing import Literal

from example.item.item import ItemKey
from example.scene.scene_common import AUDIO_DIR, TMX_DIR, alert_sound
from nextrpg import (
    DISMISS_EVENT,
    GameState,
    MapMove,
    MapSpec,
    MusicSpec,
    NpcSpec,
    PlayerSpec,
    Text,
    fade_out_character,
    map_scene,
    story,
)


@map_scene("exterior")
def exterior_scene(player: PlayerSpec, state: GameState) -> MapSpec:
    # Local import to avoid a circular import between the two maps.
    from example.scene.interior_scene import interior_scene

    return MapSpec(
        tmx=TMX_DIR / "exterior.tmx",
        player=player,
        npc=NpcSpec(unique_name="fruit", event=pick_up_fruit),
        move=MapMove("from_exterior", "to_interior", interior_scene),
        music=MusicSpec(AUDIO_DIR / "bgm2.mp3"),
    )


@story
def pick_up_fruit(player, npc, scene, state) -> Literal[DISMISS_EVENT]:
    alert_sound().play(scene.world.audio)
    fade_out_character(npc)

    cfg = scene.world.config.say_text_style
    icon = scene.world.config.rpg.item.get_icon(ItemKey.FRUIT) or ""
    scene: Text("You picked up the fruit! ", cfg) + icon

    state.inventory.add(ItemKey.FRUIT)
    return DISMISS_EVENT
