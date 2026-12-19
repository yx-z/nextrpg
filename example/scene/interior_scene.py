# mypy: ignore-errors
# pyright: reportRedeclaration=false, reportInvalidTypeForm=false, reportGeneralTypeIssues=false, reportUndefinedVariable=false
"""Messages, NPCs and a save-persisted story for the interior map."""

from dataclasses import dataclass
from typing import Any, Literal

from example.scene.character import create_character_drawing
from example.scene.scene_common import AUDIO_DIR, TMX_DIR, alert_sound
from nextrpg import (
    DISMISS_EVENT,
    AvatarPosition,
    Color,
    EventSpec,
    GameState,
    MapMove,
    MapSpec,
    MusicSpec,
    NpcEventStartMode,
    NpcSpec,
    PlayerSpec,
    Text,
    cutscene,
    map_scene,
    savable,
    story,
)


@map_scene("interior")
def interior_scene(player: PlayerSpec, state: GameState) -> MapSpec:
    # Local import to avoid a circular import between the two maps.
    from example.scene.exterior_scene import exterior_scene

    return MapSpec(
        tmx=TMX_DIR / "interior.tmx",
        player=player,
        move=MapMove("from_interior", "to_exterior", exterior_scene),
        npc=(
            greet_npc("$PixelFantasy_2-Priscilla.png", "Priscilla"),
            greet_npc("$PixelFantasy_3-Gale.png", "Gale"),
            NpcSpec(
                unique_name="Auto",
                event=EventSpec(enter_room, NpcEventStartMode.COLLIDE),
            ),
        ),
        music=MusicSpec(AUDIO_DIR / "bgm1.mp3"),
    )


def greet_npc(file: str, name: str) -> NpcSpec:
    return NpcSpec(
        unique_name=name,
        character_drawing=create_character_drawing(file),
        event=StatefulGreet(),
    )


@story
def enter_room(player, npc, scene, state) -> Literal[DISMISS_EVENT]:
    # Sound effect triggered by the story.
    alert_sound().play(scene.world.audio)

    # Messages on screen.
    scene: "You've entered this room!"  # type: ignore
    # Testing Chinese characters.
    scene: "中文测试!"  # type: ignore

    # Don't trigger the event again.
    return DISMISS_EVENT


@savable("example.stateful_greet")
@dataclass
class StatefulGreet:
    """Example of persisting state across NPC events and game saves."""

    count: int = 1

    # Adds widescreen/cutscene bars while this story runs.
    @cutscene
    def __call__(self, player, npc, scene, state) -> Any:
        cfg = scene.world.config.say_text_style
        scene["Interior Scene"]: (  # noqa: B032 - DSL dialogue annotation
            Text("Greetings!", cfg.with_size(40))
            + Text("This is...\n a sample ", cfg)
            + Text("nextrpg event", cfg.with_color(Color(128, 0, 255)))
        )

        npc: "Nice to meet you! What's your name?"  # type: ignore
        # Supply options via brackets (here: place the avatar on the right).
        player[AvatarPosition.RIGHT]: f"Hello {npc.name}! I am {player.name}."  # noqa: B032 - DSL annotation
        npc: f"Hi! We've met {self.count} time(s)!"

        # State change saved with the game.
        self.count += 1
