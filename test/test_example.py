import pygame

from nextrpg import (
    Config,
    Game,
    GameSave,
    KeyDown,
    MapScene,
    MenuOverlay,
    PanelScene,
    RpgConfig,
    SaveConfig,
    SaveStore,
    Size,
    TextConfig,
    TransitionConfig,
    Vec2,
    WindowConfig,
)


def test_example_title_start_travel_menu_save_and_restore(tmp_path):
    from example.component.menu import MENU_CONFIG
    from example.component.title import title
    from example.item.item import ITEM_CONFIG

    # Importing the map modules registers their @map_scene factories.
    from example.scene import exterior_scene as _exterior  # noqa: F401
    from example.scene import interior_scene as _interior  # noqa: F401

    cfg = Config(
        window=WindowConfig(size=Size(1280, 720), resizable=False),
        text=TextConfig(size=20),
        menu=MENU_CONFIG,
        rpg=RpgConfig(item=ITEM_CONFIG),
        save=SaveConfig(directory=tmp_path),
        transition=TransitionConfig(fade_duration=0.0),
    )
    game = Game(title, config=cfg)
    world = game.world
    game.tick(1 / 60)
    assert isinstance(world.current_scene, PanelScene)
    # The entry scene is built inside the game's config scope, so un-styled
    # panels pick up the configured text style rather than the default.
    assert world.current_scene.panel.style == cfg.text
    assert [b.spec.label for b in world.current_scene.panel.buttons] == [
        "start",
        "load",
        "options",
        "exit",
    ]

    # Start -> exterior map.
    world.dispatch(KeyDown(pygame.K_RETURN))
    game.tick(1 / 60)
    exterior = world.current_scene
    assert isinstance(exterior, MapScene)
    assert exterior.spec.map_id == "exterior"
    assert [n.unique_name for n in exterior.npcs] == ["fruit"]
    assert exterior.player.pos == Vec2(925, 729)

    # Walk into the "to_interior" trigger rectangle.
    trigger = exterior.map.object_shape("to_interior")
    exterior.player.pos = Vec2(
        trigger.x + trigger.width / 2, trigger.y + trigger.height + 4
    )
    world.dispatch(KeyDown(pygame.K_UP))
    for _ in range(3):
        game.tick(1 / 60)
    world.dispatch(KeyDown(pygame.K_UP))  # key repeat is ignored
    world.dispatch(KeyDown(pygame.K_UP))
    # KeyUp is imported lazily to keep the import list short.
    from nextrpg import KeyUp

    world.dispatch(KeyUp(pygame.K_UP))
    for _ in range(5):
        game.tick(1 / 60)
    interior = world.current_scene
    assert isinstance(interior, MapScene)
    assert interior.spec.map_id == "interior"
    assert interior.player.pos == Vec2(650.333, 643.667)
    assert {n.unique_name for n in interior.npcs} == {"Priscilla", "Gale", "Auto"}

    # Open the in-game menu and save into slot 0.
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    for _ in range(20):
        game.tick(1 / 60)
    overlay = world.current_scene
    assert isinstance(overlay, MenuOverlay)
    assert overlay.panel.ready
    world.dispatch(KeyDown(pygame.K_RETURN))  # "save" opens the slot panel
    for _ in range(20):
        game.tick(1 / 60)
    assert overlay.panel._child is not None and overlay.panel._child.ready
    world.dispatch(KeyDown(pygame.K_RETURN))  # slot 0
    for _ in range(2):
        game.tick(1 / 60)
    assert overlay.panel._child.buttons[0].spec.label.startswith("Save #0:")
    saved = SaveStore("0", tmp_path).load(GameSave)
    assert saved is not None
    assert saved.map_id == "interior"
    assert saved.player_position == interior.player.pos

    restored_scene, _restored_state = saved.restore()
    assert restored_scene.spec.map_id == "interior"
    restored_gale = next(
        n for n in restored_scene.npcs if n.unique_name == "Gale"
    )
    assert type(restored_gale.event.story).__name__ == "StatefulGreet"
    assert restored_gale.event.story.count == 1

    # Cancel closes the child panel, then the menu.
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    game.tick(1 / 60)
    assert overlay.panel._child is None
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    game.tick(1 / 60)
    assert world.current_scene is interior
    game.close()
