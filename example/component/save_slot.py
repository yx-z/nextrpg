"""Save-slot panel shared by the title screen and the in-game menu."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from nextrpg import (
    AddChildWidget,
    Button,
    ButtonSpec,
    GameSaveMeta,
    GameState,
    PanelSpec,
    SaveStore,
    ScrollDirection,
    Size,
)

TMX_DIR = Path(__file__).resolve().parent / "tmx"
SAVE_SLOTS = 10

type ClickSaveSlot = Callable[[Button, GameState, str], Any]


def create_save_panel(
    click_save_slot: ClickSaveSlot,
) -> Callable[[Button, GameState], AddChildWidget]:
    def on_click(button: Button, state: GameState) -> AddChildWidget:
        directory = button.world.config.save.directory
        return AddChildWidget(
            PanelSpec(
                name="panel",
                direction=ScrollDirection.VERTICAL,
                loop=False,
                enter_animation=True,
                widgets=tuple(
                    create_save_slot(str(slot), click_save_slot, directory)
                    for slot in range(SAVE_SLOTS)
                ),
            )
        )

    return on_click


def create_save_slot(
    slot: str,
    click_save_slot: ClickSaveSlot,
    directory: Path | str | None = None,
) -> ButtonSpec:
    meta = SaveStore(slot, directory).load(GameSaveMeta)
    label = (
        f"Save #{slot}: {meta.save_time_str}"
        if meta is not None
        else f"Empty Save Slot #{slot}"
    )
    return ButtonSpec(
        label=label,
        on_click=lambda button, state: click_save_slot(button, state, slot),
        size=Size(400, 72),
    )
