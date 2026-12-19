from dataclasses import dataclass
from enum import auto

import pygame
import pytest
from pygame import Surface

from nextrpg import (
    DISMISS_EVENT,
    BaseItemKey,
    Config,
    Direction,
    EventSpec,
    GameSave,
    KeyDown,
    KeyUp,
    MapFactory,
    MapMove,
    MapScene,
    MapSpec,
    NpcEventStartMode,
    NpcSpec,
    Rect,
    SaveStore,
    Say,
    Size,
    TransitionConfig,
    Vec2,
    WindowConfig,
    World,
    fade_out_character,
    load_tilemap,
    savable,
    story,
)


class ItemKey(BaseItemKey):
    FRUIT = auto()


@story
def talk_story(player, npc, scene, state):
    npc: "Hi!"
    return DISMISS_EVENT


@story
def area_story(player, npc, scene, state):
    return None


@story
def pick_story(player, npc, scene, state):
    fade_out_character(npc)
    state.inventory.add(ItemKey.FRUIT)
    return DISMISS_EVENT


@savable("test.map_counter")
@dataclass
class CounterStory:
    count: int = 0

    @story
    def __call__(self, player, npc, scene, state):
        npc: f"Count {self.count}"
        self.count += 1
        return DISMISS_EVENT


BIG_MAP_XML = (
    """<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" tiledversion="1.10.2" orientation="orthogonal" renderorder="right-down" width="16" height="10" tilewidth="48" tileheight="48" infinite="0" nextlayerid="4" nextobjectid="4">
 <tileset firstgid="1" name="tiles" tilewidth="48" tileheight="48" tilecount="2" columns="2">
  <image source="tiles.png" width="96" height="48"/>
 </tileset>
 <layer id="1" name="background" width="16" height="10">
  <data encoding="csv">"""
    + ",".join("1" for _ in range(160))
    + """</data>
 </layer>
 <objectgroup id="2" name="move">
  <object id="1" name="spawn" x="384" y="280"/>
 </objectgroup>
</map>
"""
)


@pytest.fixture
def maps(assets):
    holder: dict[str, MapFactory] = {}

    def map_a_fn(player, state):
        return MapSpec(
            tmx=assets["map_a"],
            player=player,
            map_id="test_map_a",
            npc=(
                NpcSpec(
                    unique_name="Gale",
                    character_drawing=player.character_drawing,
                    event=CounterStory(),
                ),
                NpcSpec(
                    unique_name="Area",
                    event=EventSpec(area_story, NpcEventStartMode.COLLIDE),
                ),
                NpcSpec(unique_name="fruit", event=EventSpec(pick_story)),
            ),
            move=MapMove("spawn", "exit", holder["b"]),
        )

    def map_b_fn(player, state):
        return MapSpec(
            tmx=assets["map_b"],
            player=player,
            map_id="test_map_b",
            npc=(
                NpcSpec(
                    unique_name="Smith",
                    character_drawing=player.character_drawing,
                ),
            ),
            move=MapMove("spawn", "back", holder["a"]),
        )

    holder["a"] = MapFactory("test_map_a", map_a_fn)
    holder["b"] = MapFactory("test_map_b", map_b_fn)
    holder["assets"] = assets  # type: ignore[assignment]
    yield holder


def make_world(maps=()) -> World:
    cfg = Config(
        window=WindowConfig(size=Size(640, 360), resizable=False),
        transition=TransitionConfig(fade_duration=0.0),
    )
    return World(config=cfg, screen=Surface((640, 360)), maps=maps)


def finish_story(world: World, scene: MapScene, limit: int = 300) -> None:
    for _ in range(limit):
        if scene.runner is None:
            return
        world.dispatch(KeyDown(pygame.K_RETURN))
        world.tick(1 / 60)
    assert scene.runner is None, "story did not finish within the frame budget"


def test_tilemap_parses_layers_tiles_objects_and_collisions(assets):
    tilemap = load_tilemap(assets["map_a"])
    assert tilemap.width == 192
    assert tilemap.height == 144
    assert tilemap.tile_width == 48
    assert tilemap.tile_height == 48
    assert len(tilemap.background_layers) == 1
    background = tilemap.background_layers[0]
    assert background.surface is not None
    assert background.surface.get_size() == (192, 144)
    # A tile layer named "foreground" must not be classified as background
    # (the word "background" is a substring of "foreground").
    assert len(tilemap.foreground_tiles) == 1
    assert tilemap.above_tiles == []
    foreground = tilemap.foreground_tiles[0]
    assert foreground.pos == Vec2(48, 48)
    assert foreground.bottom == 96
    # Tile gid 2 has a 2-frame animation (100ms per frame) in the fixture.
    first = foreground.graphic.drawing_at(0.0)
    second = foreground.graphic.drawing_at(0.15)
    assert first is not None and second is not None
    assert first.surface.get_at((5, 5)) != second.surface.get_at((5, 5))

    assert tilemap.collisions == (Rect(144, 0, 48, 144),)
    assert tilemap.has_object("Gale")
    assert not tilemap.has_object("nope")
    with pytest.raises(KeyError):
        tilemap.get_object("nope")
    assert tilemap.object_point("Gale") == Vec2(96, 66)
    assert tilemap.object_point("fruit") == Vec2(174, 100)
    assert tilemap.object_point("Area") == Vec2(0, 48)
    assert tilemap.object_shape("exit") == Rect(0, 0, 48, 48)
    assert tilemap.object_shape("Area") == (
        Vec2(0, 48),
        Vec2(48, 48),
        Vec2(48, 96),
        Vec2(0, 96),
    )
    with pytest.raises(ValueError):
        tilemap.object_shape("Gale")
    names = {getattr(o, "name", None) for o in tilemap.objects_in("move")}
    assert names == {"exit", "spawn"}
    assert tilemap.objects_in("missing") == []


def test_map_scene_builds_characters_and_draws(assets):
    player_spec = assets["player"](Vec2(96, 120))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Gale",
                character_drawing=player_spec.character_drawing,
                event=talk_story,
            ),
            NpcSpec(
                unique_name="Area",
                event=EventSpec(area_story, NpcEventStartMode.COLLIDE),
            ),
            NpcSpec(unique_name="fruit", event=pick_story),
        ),
    )
    scene = spec.build()
    assert scene.player.pos == Vec2(96, 120)
    by_name = {npc.unique_name: npc for npc in scene.npcs}

    gale = by_name["Gale"]
    assert gale.visible and gale.blocking
    assert gale.event is not None and gale.event.start_mode is NpcEventStartMode.CONFIRM

    area = by_name["Area"]
    assert not area.visible and not area.blocking
    assert area.trigger_polygon == (
        Vec2(0, 48),
        Vec2(48, 48),
        Vec2(48, 96),
        Vec2(0, 96),
    )
    assert area.drawing is None

    fruit = by_name["fruit"]
    assert fruit.visible and fruit.blocking
    assert fruit.drawing is not None
    assert fruit.drawing.size == Size(48, 48)
    assert fruit.pos == Vec2(174, 100)

    assert isinstance(scene.say("hello"), Say)

    world = make_world()
    world.set_scene(scene)
    world.tick(1 / 60)
    pixels = sum(
        1
        for x in range(0, 640, 8)
        for y in range(0, 360, 8)
        if world.screen is not None
        and world.screen.get_at((x, y))[:3] != (0, 0, 0)
    )
    assert pixels > 0
    # F3 toggles the debug overlay and debug drawing executes without errors.
    world.dispatch(KeyDown(pygame.K_F3))
    assert world.debug_enabled
    world.tick(1 / 60)
    world.dispatch(KeyDown(pygame.K_F3))
    assert not world.debug_enabled

    # A map with no map_id cannot be saved.
    with pytest.raises(ValueError):
        GameSave.create(scene, world.state)


def test_background_blit_is_correctly_clipped_when_camera_scrolls(assets, tmp_path):
    big = tmp_path / "big_map.tmx"
    big.write_text(BIG_MAP_XML, "utf-8")
    player_spec = assets["player"](Vec2(384, 280))
    scene = MapSpec(tmx=big, player=player_spec).build()
    world = make_world()
    world.set_scene(scene)
    world.tick(1 / 60)
    offset = scene.camera_offset
    # The map (768x480) is larger than the 640x360 screen on both axes, so the
    # camera offset is negative and the background layer is cropped on all
    # four sides. The camera centres on the player sprite's middle.
    assert offset == Vec2(-64, -84)
    screen = world.screen
    assert screen is not None
    green = (40, 160, 60)
    player_rect = scene.player.sprite_rect.moved(offset)
    checked = 0
    for x in range(0, 640, 16):
        for y in range(0, 360, 16):
            if (
                player_rect.left <= x < player_rect.right
                and player_rect.top <= y < player_rect.bottom
            ):
                continue
            assert screen.get_at((x, y))[:3] == green, (x, y)
            checked += 1
    assert checked > 800
    for corner in ((0, 0), (639, 0), (0, 359), (639, 359)):
        assert screen.get_at(corner)[:3] == green


def test_player_movement_collision_and_stop(assets):
    player_spec = assets["player"](Vec2(96, 120))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Gale",
                character_drawing=player_spec.character_drawing,
            ),
        ),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)

    world.dispatch(KeyDown(pygame.K_RIGHT))
    for _ in range(5):
        world.tick(1 / 60)
    assert scene.player.moving
    assert scene.player.pos.x > 96
    for _ in range(55):
        world.tick(1 / 60)
    # The collision wall occupies x in [144, 192]; the 8px-wide feet box stops
    # the player just before it.
    assert 135 <= scene.player.pos.x <= 141
    assert scene.player.pos.y == 120
    assert scene.player.direction is Direction.RIGHT
    assert not scene.player.moving

    # The NPC is blocking: walking up must stop before overlapping Gale's
    # collision rect at (96, 66).
    world.dispatch(KeyUp(pygame.K_RIGHT))
    world.tick(1 / 60)
    assert not scene.player.moving
    scene.player.pos = Vec2(96, 120)
    world.dispatch(KeyDown(pygame.K_UP))
    for _ in range(120):
        world.tick(1 / 60)
    assert 66 < scene.player.pos.y < 100
    assert scene.player.direction is Direction.UP


def test_player_moves_diagonally_with_eight_way_keyboard_input(assets):
    player_spec = assets["player"](Vec2(48, 36))
    scene = MapSpec(tmx=assets["map_a_no_move"], player=player_spec).build()
    world = make_world()
    world.set_scene(scene)
    start = scene.player.pos

    world.dispatch(KeyDown(pygame.K_RIGHT))
    world.dispatch(KeyDown(pygame.K_DOWN))
    for _ in range(12):
        world.tick(1 / 60)
    pos = scene.player.pos
    dx, dy = pos.x - start.x, pos.y - start.y
    assert dx > 20 and dy > 20
    # Equal components: diagonal movement is normalized to the walking speed.
    assert abs(dx - dy) < 1e-6
    # 200 px/s diagonally for 0.2 s = 40 px of travel.
    assert abs((dx**2 + dy**2) ** 0.5 - 40.0) < 1e-6
    assert scene.player.direction is Direction.DOWN_RIGHT

    # Releasing one axis falls back to the cardinal direction.
    world.dispatch(KeyUp(pygame.K_DOWN))
    world.tick(1 / 60)
    assert scene.player.direction is Direction.RIGHT
    y = scene.player.pos.y
    world.tick(1 / 60)
    assert scene.player.pos.y == y
    assert scene.player.direction is Direction.RIGHT
    world.dispatch(KeyUp(pygame.K_RIGHT))


def test_diagonal_facing_confirm_target(assets):
    player_spec = assets["player"](Vec2(96, 116))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Gale",
                character_drawing=player_spec.character_drawing,
                event=talk_story,
            ),
        ),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)
    world.tick(1 / 60)

    # Gale sits north-east of this spot: facing up-right finds the NPC,
    # facing down-left points away from it.
    scene.player.pos = Vec2(66, 96)
    scene.player.direction = Direction.UP_RIGHT
    world.tick(1 / 60)
    assert scene.focus_npc is not None
    assert scene.focus_npc.unique_name == "Gale"
    scene.player.direction = Direction.DOWN_LEFT
    world.tick(1 / 60)
    assert scene.focus_npc is None


def test_confirm_event_runs_dialogue_and_dismisses(assets):
    player_spec = assets["player"](Vec2(96, 116))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Gale",
                character_drawing=player_spec.character_drawing,
                event=talk_story,
            ),
        ),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)
    scene.player.direction = Direction.UP
    world.tick(1 / 60)
    assert scene.focus_npc is not None
    assert scene.focus_npc.unique_name == "Gale"

    world.dispatch(KeyDown(pygame.K_z))
    assert scene.runner is not None
    assert isinstance(scene.runner.effect, Say)
    assert scene.runner.effect._name == "Gale"
    assert scene.runner.effect.message == "Hi!"
    world.tick(1 / 60)
    finish_story(world, scene)

    gale = scene.npcs[0]
    assert gale.restart_event is False
    logs = list(world.logs)
    assert any("talk_story" in line and "Gale" in line for line in logs)
    assert any("dismissed" in line for line in logs)

    # Dismissed events never trigger again.
    scene.player.direction = Direction.UP
    world.dispatch(KeyDown(pygame.K_z))
    assert scene.runner is None


def test_confirm_requires_facing_and_range(assets):
    player_spec = assets["player"](Vec2(96, 116))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Gale",
                character_drawing=player_spec.character_drawing,
                event=talk_story,
            ),
        ),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)
    scene.player.direction = Direction.DOWN
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert scene.runner is None
    scene.player.direction = Direction.UP
    scene.player.pos = Vec2(96, 30)
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert scene.runner is None


def test_collide_event_triggers_once_per_entry(assets):
    player_spec = assets["player"](Vec2(96, 120))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(
            NpcSpec(
                unique_name="Area",
                event=EventSpec(area_story, NpcEventStartMode.COLLIDE),
            ),
        ),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)
    world.tick(1 / 60)
    assert not any("area_story" in line for line in world.logs)

    scene.player.pos = Vec2(24, 80)
    world.tick(1 / 60)
    assert sum("area_story" in line for line in world.logs) == 1
    world.tick(1 / 60)
    world.tick(1 / 60)
    assert sum("area_story" in line for line in world.logs) == 1

    scene.player.pos = Vec2(96, 120)
    world.tick(1 / 60)
    scene.player.pos = Vec2(24, 80)
    world.tick(1 / 60)
    assert sum("area_story" in line for line in world.logs) == 2


def test_fruit_tile_event_fades_character_and_updates_inventory(assets):
    player_spec = assets["player"](Vec2(174, 148))
    spec = MapSpec(
        tmx=assets["map_a_no_move"],
        player=player_spec,
        npc=(NpcSpec(unique_name="fruit", event=pick_story),),
    )
    scene = spec.build()
    world = make_world()
    world.set_scene(scene)
    fruit = scene.npcs[0]
    # Stand just below the fruit, facing it (fruit bottom-centre is y=100).
    scene.player.pos = Vec2(174, 152)
    scene.player.direction = Direction.UP
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert scene.runner is not None
    for _ in range(120):
        world.tick(1 / 60)
        if scene.runner is None:
            break
    assert scene.runner is None
    assert not fruit.visible
    assert fruit.alpha == 0.0
    assert not fruit.restart_event
    assert world.state.inventory.count(ItemKey.FRUIT) == 1


def test_map_move_switches_scene_and_reuses_cached_map(maps):
    assets = maps["assets"]
    world = make_world()
    player = assets["player"](Vec2(96, 120))
    scene_a = maps["a"](player, world.state).build()
    assert isinstance(scene_a, MapScene)
    world.set_scene(scene_a)
    world.tick(1 / 60)

    # Step into the exit rectangle at the top-left of map A.
    scene_a.player.pos = Vec2(24, 30)
    world.tick(1 / 60)
    scene_b = world.current_scene
    assert isinstance(scene_b, MapScene)
    assert scene_b.spec.map_id == "test_map_b"
    assert scene_b.player.pos == Vec2(24, 96)
    assert [n.unique_name for n in scene_b.npcs] == ["Smith"]
    assert world.map_cache.get("test_map_a") is scene_a

    # Step into map B's "back" rectangle -> returns to the cached map A.
    scene_b.player.pos = Vec2(120, 30)
    world.tick(1 / 60)
    assert world.current_scene is scene_a
    assert scene_a.player.pos == Vec2(96, 120)
    assert world.map_cache.get("test_map_b") is scene_b


def test_game_save_roundtrip_restores_map_player_and_npc_state(assets, maps, tmp_path):
    world = make_world(maps=(maps["a"], maps["b"]))
    player = assets["player"](Vec2(96, 116))
    scene = maps["a"](player, world.state).build()
    world.set_scene(scene)
    scene.player.direction = Direction.UP
    world.dispatch(KeyDown(pygame.K_z))
    assert scene.runner is not None
    world.tick(1 / 60)
    finish_story(world, scene)

    gale = next(n for n in scene.npcs if n.unique_name == "Gale")
    assert gale.event is not None
    assert gale.event.story.count == 1
    assert gale.restart_event is False

    save = GameSave.create(scene, world.state)
    assert save.map_id == "test_map_a"
    assert save.player_position == scene.player.pos
    assert save.player_direction is Direction.UP
    snapshot = save.npcs["Gale"]
    assert snapshot.gone is True
    assert snapshot.event is not None and snapshot.event.count == 1

    store = SaveStore("slot", tmp_path)
    store.save(save, label="test")
    loaded = store.load(GameSave)
    assert loaded is not None
    restored_scene, restored_state = loaded.restore(
        world.config, maps=world.maps
    )
    assert restored_scene.spec.map_id == "test_map_a"
    assert restored_scene.player.pos == scene.player.pos
    assert restored_scene.player.direction is Direction.UP
    restored_gale = next(
        n for n in restored_scene.npcs if n.unique_name == "Gale"
    )
    assert restored_gale.restart_event is False
    assert restored_gale.event is not None
    assert restored_gale.event.story.count == 1
    assert restored_state.inventory.count(ItemKey.FRUIT) == 0
