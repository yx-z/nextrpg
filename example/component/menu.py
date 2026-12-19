"""In-game menu overlay (opened with the cancel/menu key on a map)."""

from example.component.save_slot import (
    TMX_DIR,
    create_save_panel,
    create_save_slot,
)
from example.component.title import title
from nextrpg import (
    Button,
    ButtonSpec,
    GameSave,
    GameState,
    GoTo,
    MapScene,
    MenuConfig,
    PanelSpec,
    ReplaceWidget,
    SaveStore,
    ScrollDirection,
)


def title_scene(button: Button, state: GameState) -> GoTo:
    button.world.audio.stop_music()
    return GoTo(title)


def click_save_slot(
    from_button: Button, state: GameState, slot: str
) -> ReplaceWidget:
    scene = from_button.scene
    assert isinstance(
        scene, MapScene
    ), f"Expected the menu to be opened from a MapScene, got {scene!r}."
    save = GameSave.create(scene, state)
    directory = from_button.world.config.save.directory
    SaveStore(slot, directory).save(save, label=scene.spec.map_id or "")
    return ReplaceWidget(
        create_save_slot(slot, click_save_slot, directory), from_button
    )


def menu_widget() -> PanelSpec:
    return PanelSpec(
        name="buttons",
        direction=ScrollDirection.HORIZONTAL,
        enter_animation=True,
        widgets=(
            ButtonSpec("save", create_save_panel(click_save_slot)),
            ButtonSpec("title", title_scene),
        ),
    )


MENU_CONFIG = MenuConfig(menu_widget, TMX_DIR / "menu.tmx")
