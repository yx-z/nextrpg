"""Title scene: background image from Tiled plus a horizontal button row."""

from typing import Any

from example.component.save_slot import TMX_DIR, create_save_panel
from example.scene.character import create_player
from example.scene.exterior_scene import exterior_scene
from nextrpg import (
    Button,
    ButtonSpec,
    GameSave,
    GameSaveMeta,
    GameState,
    GoTo,
    Panel,
    PanelScene,
    PanelSpec,
    QuitGame,
    SaveStore,
    Scene,
    ScrollDirection,
    WidgetLoader,
    World,
)


def start_game(world: World) -> Scene:
    # Both map modules must be imported for their @map_scene registrations.
    from example.scene import interior_scene  # noqa: F401

    player = create_player()
    return exterior_scene(player, world.state).build()


def click_start(button: Button, state: GameState) -> GoTo:
    return GoTo(start_game)


def click_load(button: Button, state: GameState, slot: str) -> GoTo | None:
    store = SaveStore(slot)
    if store.load(GameSaveMeta) is None:
        return None

    def load_game(world: World) -> tuple[Scene, GameState]:
        from example.scene import interior_scene  # noqa: F401

        save = store.load(GameSave)
        if save is None:
            raise FileNotFoundError(f"Save slot #{slot} is empty.")
        return save.restore()

    return GoTo(load_game)


def title(*_: Any) -> PanelScene:
    loader = WidgetLoader(TMX_DIR / "title.tmx")
    panel = Panel(
        loader,
        PanelSpec(
            name="buttons",
            direction=ScrollDirection.HORIZONTAL,
            loop=True,
            widgets=(
                ButtonSpec("start", click_start),
                ButtonSpec("load", create_save_panel(click_load)),
                ButtonSpec("options", print),  # TODO: implement options.
                ButtonSpec("exit", lambda button, state: QuitGame()),
            ),
        ),
        is_root=True,
        animate=False,
    )
    return PanelScene(panel, loader.image_layer("background"))
