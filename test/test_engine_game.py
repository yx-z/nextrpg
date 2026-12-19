import asyncio

import pygame
import pytest
from pygame import Surface

from nextrpg import (
    Color,
    Config,
    Game,
    KeyDown,
    KeyUp,
    MouseDown,
    MouseMove,
    QuitRequested,
    Scene,
    Size,
    TextConfig,
    TransitionConfig,
    Vec2,
    WindowConfig,
    WindowResized,
    World,
)
from nextrpg.drawing import Canvas


class RecordingScene(Scene):
    def __init__(self, name: str = "scene") -> None:
        self.name = name
        self.handled = []
        self.entered = 0
        self.exited = 0
        self.updates = 0
        self.draws = 0
        self.config_titles = []

    def enter(self, world: World) -> None:
        self.entered += 1

    def exit(self) -> None:
        self.exited += 1

    def update(self, dt: float, world: World) -> None:
        self.updates += 1
        self.config_titles.append(world.config.window.title)

    def handle(self, event, world: World) -> None:
        self.handled.append(event)

    def draw(self, canvas: Canvas, world: World) -> None:
        self.draws += 1
        canvas.rect(canvas.area, Color(0, 60, 120, 255))


def make_world(fade: float = 0.0) -> World:
    cfg = Config(
        window=WindowConfig(title="test", size=Size(320, 180), resizable=False),
        transition=TransitionConfig(fade_duration=fade),
    )
    return World(config=cfg, screen=Surface((320, 180)))


def test_scene_stack_lifecycle():
    world = make_world()
    base = RecordingScene("base")
    overlay = RecordingScene("overlay")
    world.set_scene(base)
    assert base.entered == 1
    assert world.current_scene is base

    world.push_scene(overlay)
    assert world.current_scene is overlay
    assert overlay.entered == 1
    world.dispatch(KeyDown(pygame.K_a))
    assert isinstance(overlay.handled[-1], KeyDown)
    assert base.handled == []
    world.update(0.5)
    assert overlay.updates == 1 and base.updates == 0
    assert overlay.config_titles == ["test"]

    popped = world.pop_scene()
    assert popped is overlay
    assert overlay.exited == 1
    assert world.current_scene is base
    # The base scene is never popped.
    assert world.pop_scene() is None
    assert world.current_scene is base

    replacement = RecordingScene("replacement")
    world.set_scene(replacement)
    assert base.exited == 1
    assert replacement.entered == 1
    world.set_scene(replacement)
    assert replacement.exited == 1 and replacement.entered == 2


def test_transition_go_fades_and_applies_factory():
    world = make_world(fade=0.2)
    first = RecordingScene("first")
    world.set_scene(first)
    built = []
    second = RecordingScene("second")

    def factory(w: World) -> Scene:
        built.append(w)
        return second

    world.go(factory)
    assert built == []
    # The fade is an overlay scene on top of the current scene; input is
    # consumed while it runs.
    assert world.scenes[0] is first and world.scene_below_overlay() is first
    world.dispatch(KeyDown(pygame.K_a))
    assert first.handled == []
    world.update(0.1)
    assert world.scenes[0] is first
    assert built == []
    world.update(0.15)
    assert built == [world]
    # The new scene was swapped in underneath the fade overlay.
    assert world.scenes[0] is second
    assert world.current_scene is not second
    world.update(0.25)
    assert world.current_scene is second
    world.dispatch(KeyDown(pygame.K_b))
    assert isinstance(second.handled[-1], KeyDown)


def test_transition_factory_can_return_state_pair():
    world = make_world(fade=0.0)
    new_state = world.state
    scene = RecordingScene("loaded")
    world.go(lambda w: (scene, new_state))
    assert world.current_scene is scene
    assert world.state is new_state


def test_go_clears_map_cache_unless_keep_maps():
    world = make_world(fade=0.0)
    scene = RecordingScene()
    world.set_scene(scene)
    world.map_cache["a"] = object()
    world.go(lambda w: RecordingScene("next"), keep_maps=True)
    assert "a" in world.map_cache
    world.map_cache["a"] = object()
    world.go(lambda w: RecordingScene("next2"))
    assert world.map_cache == {}


def test_debug_toggle_and_render_overlay():
    world = make_world()
    world.set_scene(RecordingScene())
    world.log("first log")
    world.tick(1 / 60)
    assert world.scenes[0].draws == 1
    world.dispatch(KeyDown(pygame.K_F3))
    assert world.debug_enabled is not world.config.debug.enabled
    world.tick(1 / 60)
    # F3 events are consumed and not forwarded to the scene.
    assert not any(
        isinstance(e, KeyDown) and e.key == pygame.K_F3
        for e in world.current_scene.handled
    )


def test_quit_requested_stops_world():
    world = make_world()
    world.set_scene(RecordingScene())
    world.dispatch(QuitRequested())
    assert not world.running


def test_game_tick_converts_pygame_events_and_quits():
    scene = RecordingScene("rec")
    game = Game(scene, config=Config(window=WindowConfig(size=Size(320, 180), resizable=False)))
    assert game.world.current_scene is scene
    game.tick(1 / 60)
    assert scene.draws == 1

    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a, unicode="a", mod=0, scancode=0))
    pygame.event.post(pygame.event.Event(pygame.KEYUP, key=pygame.K_a, mod=0, scancode=0))
    pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(12, 34), button=1))
    pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=(56, 78), rel=(0, 0), buttons=(0, 0, 0)))
    assert game.tick(1 / 60)
    assert isinstance(scene.handled[0], KeyDown) and scene.handled[0].key == pygame.K_a
    assert isinstance(scene.handled[1], KeyUp) and scene.handled[1].key == pygame.K_a
    assert scene.handled[2] == MouseDown(Vec2(12, 34), 1)
    assert scene.handled[3] == MouseMove(Vec2(56, 78))

    pygame.event.post(pygame.event.Event(pygame.QUIT))
    assert game.tick(1 / 60) is False
    assert not game.running
    game.close()


def test_game_entry_factory_forms_and_validation():
    scene = RecordingScene("factory")
    seen = []

    def factory(world: World) -> Scene:
        seen.append(world)
        return scene

    game = Game(factory, config=Config(window=WindowConfig(size=Size(200, 120), resizable=False)))
    assert game.world.current_scene is scene
    assert seen == [game.world]
    game.close()

    def zero_arg_factory() -> Scene:
        return RecordingScene("zero")

    game2 = Game(zero_arg_factory, config=Config(window=WindowConfig(size=Size(200, 120), resizable=False)))
    assert isinstance(game2.world.current_scene, RecordingScene)
    game2.close()

    bad = Game(lambda: 123, config=Config(window=WindowConfig(size=Size(200, 120), resizable=False)))
    with pytest.raises(TypeError):
        _ = bad.world
    bad.close()


def test_game_resize_scales_and_letterboxes_logical_frame():
    scene = RecordingScene("resize")
    game = Game(
        scene,
        config=Config(
            window=WindowConfig(title="resize", size=Size(320, 180), resizable=True)
        ),
    )
    game.tick(1 / 60)
    assert game.screen is game.window_surface
    assert game.scale == 1.0

    # Wider-and-taller window: 1.25x scale, 400x225 content, 7.5px bars.
    pygame.event.post(
        pygame.event.Event(pygame.VIDEORESIZE, size=(400, 240), w=400, h=240)
    )
    game.tick(1 / 60)
    resized = [e for e in scene.handled if isinstance(e, WindowResized)]
    assert resized and resized[-1].size == Size(400, 240)
    # The logical resolution (and therefore all scene layout) is unchanged.
    assert game.config.window.size == Size(320, 180)
    assert game.world.config.window.size == Size(320, 180)
    # The render target is allocated at native window pixels (1.25x), so
    # text is rasterized sharply; layout still happens in 320x180 logical.
    assert game.screen.get_size() == (400, 225)
    assert game.screen is not game.window_surface
    assert game.screen is game.world.screen
    assert game.window_surface.get_size() == (400, 240)
    assert game.scale == pytest.approx(1.25)
    window = game.window_surface
    # Letterbox bars keep the window background; content fills the middle.
    assert window.get_at((200, 2))[:3] == (0, 0, 0)
    assert window.get_at((200, 238))[:3] == (0, 0, 0)
    assert window.get_at((200, 120))[:3] == (0, 60, 120)

    # Wide window: content is pillarboxed horizontally at scale 1.0.
    pygame.event.post(
        pygame.event.Event(pygame.VIDEORESIZE, size=(640, 180), w=640, h=180)
    )
    game.tick(1 / 60)
    assert game.scale == 1.0
    assert game.screen.get_size() == (320, 180)
    window = game.window_surface
    assert window.get_at((10, 90))[:3] == (0, 0, 0)
    assert window.get_at((160, 90))[:3] == (0, 60, 120)
    assert window.get_at((480, 90))[:3] == (0, 0, 0)

    # Back to the logical size: rendering goes straight to the window again.
    pygame.event.post(
        pygame.event.Event(pygame.VIDEORESIZE, size=(320, 180), w=320, h=180)
    )
    game.tick(1 / 60)
    assert game.scale == 1.0
    assert game.screen is game.window_surface
    game.close()


def test_game_scaled_mouse_coordinates_map_back_to_logical_pixels():
    scene = RecordingScene("mouse")
    game = Game(
        scene,
        config=Config(
            window=WindowConfig(size=Size(320, 180), resizable=True)
        ),
    )
    game.tick(1 / 60)
    pygame.event.post(
        pygame.event.Event(pygame.VIDEORESIZE, size=(400, 240), w=400, h=240)
    )
    game.tick(1 / 60)
    scene.handled.clear()
    # Window center (200, 120) is logical center (160, 90).
    pygame.event.post(
        pygame.event.Event(
            pygame.MOUSEMOTION, pos=(200, 120), rel=(0, 0), buttons=(0, 0, 0)
        )
    )
    pygame.event.post(
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(10, 18), button=1)
    )
    game.tick(1 / 60)
    moves = [e for e in scene.handled if isinstance(e, MouseMove)]
    clicks = [e for e in scene.handled if isinstance(e, MouseDown)]
    assert moves and moves[-1].pos == Vec2(160, 90)
    assert clicks and clicks[-1].pos.x == pytest.approx(8.0)
    assert clicks[-1].pos.y == pytest.approx(8.4)
    game.close()


def test_game_f1_toggles_fullscreen_and_f2_toggles_fps_title():
    scene = RecordingScene("keys")
    game = Game(
        scene,
        config=Config(
            window=WindowConfig(title="keys", size=Size(320, 180), resizable=True)
        ),
    )
    game.tick(1 / 60)
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F1))
    game.tick(1 / 60)
    assert game.config.window.fullscreen is True
    assert game.world.config.window.fullscreen is True
    # Fullscreen stretches to the desktop; the render target is allocated at
    # the display's native pixels and layout stays in 320x180 logical units.
    win_w, win_h = game.window_surface.get_size()
    expected_scale = min(win_w / 320, win_h / 180)
    assert game.scale == pytest.approx(expected_scale)
    assert game.screen.get_size() == (
        round(320 * expected_scale),
        round(180 * expected_scale),
    )
    # The toggle key is consumed by the window, not sent to the scene.
    assert not any(
        isinstance(e, KeyDown) and e.key == pygame.K_F1 for e in scene.handled
    )
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F1))
    game.tick(1 / 60)
    assert game.config.window.fullscreen is False
    assert game.window_surface.get_size() == (320, 180)

    # F2 toggles the FPS readout in the window title.
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F2))
    game.tick(0.3)
    game.tick(0.3)
    assert game.config.window.show_fps_in_title is True
    caption = pygame.display.get_caption()[0]
    assert caption.startswith("keys") and "FPS" in caption
    assert not any(
        isinstance(e, KeyDown) and e.key == pygame.K_F2 for e in scene.handled
    )
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F2))
    game.tick(1 / 60)
    assert game.config.window.show_fps_in_title is False
    assert pygame.display.get_caption()[0] == "keys"
    game.close()


def test_game_entry_scene_factory_receives_world_with_game_config():
    seen = []

    class WorldAwareScene(RecordingScene):
        def __init__(self, world: World) -> None:
            super().__init__()
            seen.append(world.config.text)

    cfg = Config(
        text=TextConfig(font="Arial", size=17, bold=True),
        window=WindowConfig(size=Size(200, 120), resizable=False),
    )
    game = Game(WorldAwareScene, config=cfg)
    _ = game.world  # triggers lazy initialization and entry building
    assert seen == [cfg.text]
    game.close()


def test_game_shows_fps_in_title_when_configured():
    game = Game(
        RecordingScene(),
        config=Config(
            window=WindowConfig(title="fps", size=Size(200, 120), resizable=False, show_fps_in_title=True)
        ),
    )
    game.tick(0.3)
    game.tick(0.3)
    caption = pygame.display.get_caption()[0]
    assert caption.startswith("fps") and "FPS" in caption
    game.close()


def test_game_start_and_async_start_web_exit_when_world_quits():
    class QuitScene(Scene):
        def update(self, dt, world):
            world.quit()

    game = Game(QuitScene(), config=Config(window=WindowConfig(size=Size(160, 90), resizable=False)))
    game.start()
    assert not game.running

    game2 = Game(QuitScene(), config=Config(window=WindowConfig(size=Size(160, 90), resizable=False)))
    asyncio.run(asyncio.wait_for(game2.start_web(), timeout=5))
    assert not game2.running


def test_missing_map_factory_for_restore(assets):
    # GameSave.restore reports unregistered map ids with a clear error.
    from nextrpg import GameSave

    save = GameSave(
        map_id="never.registered",
        player=assets["player"](Vec2(0, 0)),
        player_position=Vec2(0, 0),
        player_direction=__import__("nextrpg").Direction.DOWN,
        state=None,  # type: ignore[arg-type]
    )
    with pytest.raises(KeyError):
        save.restore()
