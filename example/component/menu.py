"""In-game menu overlay (opened with the menu/cancel key on a map)."""

from example.component.save_slot import (
    TMX_DIR,
    open_save_panel,
    save_slot_button,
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
    Scene,
    ScrollDirection,
    World,
)


def title_scene(world: World) -> Scene:
    world.audio.stop_music()
    return title(world)


def save_to_slot(button: Button, state: GameState, slot: str) -> ReplaceWidget:
    scene = button.scene
    assert isinstance(
        scene, MapScene
    ), f"Expected the menu to be opened from a MapScene, got {scene!r}."
    save = GameSave.create(scene, state)
    directory = button.world.config.save.directory
    SaveStore(slot, directory).save(save, label=scene.spec.map_id or "")
    return ReplaceWidget(save_slot_button(slot, save_to_slot, directory))


def menu_widget() -> PanelSpec:
    return PanelSpec(
        "buttons",
        direction=ScrollDirection.HORIZONTAL,
        widgets=(
            ButtonSpec("save", open_save_panel(save_to_slot)),
            ButtonSpec("title", GoTo(title_scene)),
        ),
    )


MENU_CONFIG = MenuConfig(menu_widget, TMX_DIR / "menu.tmx")
