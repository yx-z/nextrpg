
import pygame
from pygame import SRCALPHA, Surface

from nextrpg import (
    Character,
    CharacterConfig,
    Direction,
    EventSpec,
    NpcEventStartMode,
    NpcSpec,
    PathWalk,
    PlayerSpec,
    Rect,
    RpgMakerCharacterDrawing,
    Vec2,
    decode,
    encode,
)
from nextrpg.drawing import Canvas


def dummy_story(player, npc, scene, state):
    return None


def test_player_spec_with_position_and_save_roundtrip(assets, tmp_path):
    player = assets["player"](Vec2(10, 20))
    assert player.coordinate_override == Vec2(10, 20)
    moved = player.with_position(Vec2(30, 40), Direction.LEFT)
    assert moved.coordinate_override == Vec2(30, 40)
    assert moved.direction is Direction.LEFT
    # original is untouched
    assert player.coordinate_override == Vec2(10, 20)
    assert player.direction is Direction.DOWN

    restored = decode(encode(player))
    assert isinstance(restored, PlayerSpec)
    assert restored.unique_name == "Reid"
    assert restored.coordinate_override == Vec2(10, 20)
    assert restored.character_drawing.size == player.character_drawing.size
    assert restored.avatar is not None


def test_npc_spec_event_coercion():
    assert NpcSpec(unique_name="a").event_spec() is None
    spec = EventSpec(dummy_story, NpcEventStartMode.COLLIDE)
    npc = NpcSpec(unique_name="a", event=spec)
    assert npc.event_spec() is spec
    npc_callable = NpcSpec(unique_name="b", event=dummy_story)
    coerced = npc_callable.event_spec()
    assert isinstance(coerced, EventSpec)
    assert coerced.start_mode is NpcEventStartMode.CONFIRM
    import pytest

    with pytest.raises(TypeError):
        NpcSpec(unique_name="c", event=123).event_spec()


def test_character_collision_and_trigger_geometry(assets):
    player_spec = assets["player"](Vec2(100, 100))
    ch = Character(player_spec, Vec2(100, 100), player_spec.character_drawing)
    assert ch.name == "Reid"
    assert ch.visible
    assert ch.blocking
    # drawing is 16x32 -> collision 8 x 11.2 anchored at feet.
    assert ch.drawing_size.width == 16
    assert ch.drawing_size.height == 32
    assert ch.sprite_rect == Rect(92, 68, 16, 32)
    collision = ch.collision_rect
    assert collision is not None
    assert collision.width == 8
    assert collision.height == 32 * 0.35
    assert collision.bottom <= 100

    ghost = Character(NpcSpec(unique_name="Area"), Vec2(24, 80), None)
    ghost.trigger_polygon = (Vec2(0, 48), Vec2(48, 48), Vec2(48, 96), Vec2(0, 96))
    assert ghost.collision_rect is None
    assert not ghost.visible
    assert not ghost.blocking
    assert ghost.trigger_contains(Vec2(24, 80))
    assert not ghost.trigger_contains(Vec2(90, 80))
    assert ghost.trigger_bbox == Rect(0, 48, 48, 48)

    rect_trigger = Character(NpcSpec(unique_name="Zone"), Vec2(0, 0), None)
    rect_trigger.trigger_rect = Rect(10, 10, 20, 20)
    assert rect_trigger.trigger_contains(Vec2(15, 15))
    assert not rect_trigger.trigger_contains(Vec2(5, 5))
    assert rect_trigger.trigger_bbox == Rect(10, 10, 20, 20)


def test_character_movement_substeps_and_blocking(assets):
    player_spec = assets["player"](Vec2(0, 50))
    ch = Character(
        player_spec,
        Vec2(0, 50),
        player_spec.character_drawing,
        config=CharacterConfig(move_speed=800),
    )
    # Free movement: 800 px/s for 0.1 s = 80 px.
    assert ch.move(Direction.RIGHT, 0.1, lambda p: True)
    assert ch.pos == Vec2(80, 50)
    assert ch.moving
    assert ch.direction is Direction.RIGHT
    assert ch.walk_time > 0

    # Wall at x <= 100 cannot be tunnelled through in a single large step.
    ch.pos = Vec2(50, 50)
    moved = ch.move(Direction.RIGHT, 0.1, lambda p: p.x <= 100)
    assert moved
    assert ch.pos.x <= 100
    assert ch.pos.x >= 90
    # A step into a wall stops without moving.
    before = ch.pos
    assert not ch.move(Direction.RIGHT, 0.1, lambda p: False)
    assert ch.pos == before
    assert not ch.moving
    assert ch.walk_time == 0.0


def test_character_moves_diagonally_and_slides_along_walls(assets):
    spec = assets["player"](Vec2(0, 0))
    ch = Character(
        spec,
        Vec2(0, 0),
        spec.character_drawing,
        config=CharacterConfig(move_speed=100),
    )
    # 100 px/s for 1 s diagonally = 100 px total, not 141 px.
    assert ch.move(Direction.DOWN_RIGHT, 1.0, lambda p: True)
    assert abs((ch.pos.x**2 + ch.pos.y**2) ** 0.5 - 100.0) < 1e-6
    assert abs(ch.pos.x - ch.pos.y) < 1e-6
    assert ch.direction is Direction.DOWN_RIGHT

    # A diagonal step into a wall on the right slides down along it.
    ch.pos = Vec2(0, 0)
    assert ch.move(Direction.DOWN_RIGHT, 0.5, lambda p: p.x <= 1e-9)
    assert ch.pos.x == 0
    assert abs(ch.pos.y - 100 * 0.5 / (2**0.5)) < 1e-6
    assert ch.moving
    # Blocked on both axes stops completely.
    ch.pos = Vec2(0, 0)
    assert not ch.move(Direction.DOWN_RIGHT, 0.5, lambda p: False)
    assert ch.pos == Vec2(0, 0)
    assert not ch.moving and ch.walk_time == 0.0


def test_character_face_and_current_frame(assets, tmp_path):
    sheet = Surface((144, 384), SRCALPHA)
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    for row in range(4):
        sheet.fill((*colors[row], 255), pygame.Rect(0, row * 96, 144, 96))
    path = tmp_path / "sheet.png"
    pygame.image.save(sheet, path)
    drawing = RpgMakerCharacterDrawing(path)
    spec = PlayerSpec(unique_name="Reid", character_drawing=drawing)
    ch = Character(spec, Vec2(0, 0), drawing)

    ch.face(Vec2(10, 1))
    assert ch.direction is Direction.RIGHT
    ch.face(Vec2(-10, 1))
    assert ch.direction is Direction.LEFT
    idle = ch.current_frame()
    assert idle is not None
    assert idle.size == (48, 96)
    ch.moving = True
    ch.walk_time = 0.3
    frames = {id(ch.current_frame()) for _ in range(1)}
    assert len(frames) == 1
    # Idle frame is walk column 1 of the row; different directions differ.
    ch.direction = Direction.UP
    assert ch.current_frame().surface.get_at((2, 2))[:3] == (255, 255, 0)
    # Diagonals use the horizontal row of their left/right component.
    ch.direction = Direction.DOWN_RIGHT
    assert ch.current_frame().surface.get_at((2, 2))[:3] == (0, 0, 255)
    ch.direction = Direction.UP_LEFT
    assert ch.current_frame().surface.get_at((2, 2))[:3] == (0, 255, 0)


def test_character_draw_respects_alpha_and_visibility(assets):
    spec = assets["player"](Vec2(0, 0))
    ch = Character(spec, Vec2(20, 40), spec.character_drawing)
    surface = Surface((80, 80), SRCALPHA)
    canvas = Canvas(surface)
    ch.draw(canvas, Vec2(0, 0))
    assert any(
        surface.get_at((x, y))[3] > 0 for x in range(80) for y in range(80)
    )
    surface.fill((0, 0, 0, 0))
    ch.alpha = 0.0
    ch.draw(canvas, Vec2(0, 0))
    assert not any(
        surface.get_at((x, y))[3] > 0 for x in range(80) for y in range(80)
    )
    ch.alpha = 1.0
    ch.visible = False
    ch.draw(canvas, Vec2(0, 0))
    assert not any(
        surface.get_at((x, y))[3] > 0 for x in range(80) for y in range(80)
    )


def test_character_update_path_walks_polygon(assets):
    spec = assets["player"](Vec2(0, 0))
    ch = Character(spec, Vec2(0, 0), spec.character_drawing,
                   config=CharacterConfig(move_speed=100))
    ch.path = PathWalk((Vec2(0, 0), Vec2(100, 0), Vec2(100, 100)), speed_factor=1.0)
    # 1.0 s at 100 px/s -> reaches (100, 0).
    ch.update_path(1.0)
    assert ch.pos.x == 100
    assert ch.pos.y == 0
    assert ch.direction is Direction.RIGHT
    ch.update_path(1.0)
    assert ch.pos.y == 100
    assert ch.direction is Direction.DOWN
    ch.path = None
    before = ch.pos
    ch.update_path(5.0)
    assert ch.pos == before


def test_character_set_event_preserves_mode_and_stop(assets):
    spec = assets["player"](Vec2(0, 0))
    ch = Character(spec, Vec2(0, 0), spec.character_drawing)
    first = EventSpec(dummy_story, NpcEventStartMode.COLLIDE)
    ch.event = first

    def other_story(player, npc, scene, state):
        return None

    ch.set_event(other_story)
    assert ch.event is not None
    assert ch.event.start_mode is NpcEventStartMode.COLLIDE
    assert ch.event.story is other_story
    ch.moving = True
    ch.walk_time = 1.0
    ch.stop()
    assert not ch.moving
    assert ch.walk_time == 0.0
