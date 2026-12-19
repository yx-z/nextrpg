"""Title scene: background image from Tiled plus a horizontal button row."""

from example.component.save_slot import TMX_DIR, open_save_panel
from example.scene.character import create_player
from example.scene.exterior_scene import exterior_scene
from nextrpg import (
    Button,
    ButtonSpec,
    GameSave,
    GameSaveMeta,
    GameState,
    GoTo,
    PanelScene,
    PanelSpec,
    QuitGame,
    SaveStore,
    Scene,
    ScrollDirection,
    World,
)


def start_game(world: World) -> Scene:
    player = create_player(None)
    return exterior_scene(player, world.state).build(world.config)


def load_game(button: Button, state: GameState, slot: str) -> GoTo | None:
    store = SaveStore(slot, button.world.config.save.directory)
    if store.load(GameSaveMeta) is None:
        return None

    def restore(world: World) -> tuple[Scene, GameState]:
        save = store.load(GameSave)
        if save is None:
            raise FileNotFoundError(f"Save slot #{slot} is empty.")
        return save.restore(world.config, maps=world.maps)

    return GoTo(restore)


def title(world: World) -> PanelScene:
    return PanelScene.from_tmx(
        TMX_DIR / "title.tmx",
        PanelSpec(
            "buttons",
            direction=ScrollDirection.HORIZONTAL,
            widgets=(
                ButtonSpec("start", GoTo(start_game)),
                ButtonSpec("load", open_save_panel(load_game)),
                ButtonSpec("options", print),  # TODO: implement options.
                ButtonSpec("exit", QuitGame()),
            ),
        ),
        style=world.config.text,
        background="background",
    )
