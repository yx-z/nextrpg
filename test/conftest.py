from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("NEXTRPG_HEADLESS", "1")

import pytest
from PIL import Image, ImageDraw

from nextrpg import (
    Config,
    Drawing,
    PlayerSpec,
    Size,
    StaticCharacterDrawing,
    WindowConfig,
    gpu,
)
from nextrpg.gpu import Surface


def ensure_display() -> None:
    """Make sure an OpenGL context exists (headless hidden window if needed)."""
    gpu.ensure_context()


@pytest.fixture(autouse=True)
def _display():
    ensure_display()
    yield


@pytest.fixture(scope="session")
def screen() -> Surface:
    ensure_display()
    return Surface((1280, 720))


def _save_png(path: Path, size: tuple[int, int], fills) -> None:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for box, color in fills:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=color)
    image.save(path)


def small_config() -> Config:
    return Config(window=WindowConfig(size=Size(640, 360), resizable=False))


MAP_A_XML = """<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" tiledversion="1.10.2" orientation="orthogonal" renderorder="right-down" width="4" height="3" tilewidth="48" tileheight="48" infinite="0" nextlayerid="9" nextobjectid="20">
 <tileset firstgid="1" name="tiles" tilewidth="48" tileheight="48" tilecount="2" columns="2">
  <image source="tiles.png" width="96" height="48"/>
  <tile id="1">
   <animation>
    <frame tileid="1" duration="100"/>
    <frame tileid="0" duration="100"/>
   </animation>
  </tile>
 </tileset>
 <layer id="1" name="background" width="4" height="3">
  <data encoding="csv">1,1,1,1,1,1,1,1,1,1,1,1</data>
 </layer>
 <layer id="2" name="foreground" width="4" height="3">
  <data encoding="csv">0,0,0,0,0,2,0,0,0,0,0,0</data>
 </layer>
 <objectgroup id="3" name="collision" class="collision">
  <object id="1" type="collision" x="144" y="0" width="48" height="144"/>
 </objectgroup>
 <objectgroup id="4" name="move">
  <object id="2" name="exit" x="0" y="0" width="48" height="48"/>
  <object id="3" name="spawn" x="96" y="120"/>
 </objectgroup>
 <objectgroup id="5" name="npc">
  <object id="6" name="Gale" x="96" y="66"/>
  <object id="7" name="Area" x="0" y="48"><polygon points="0,0 48,0 48,48 0,48"/></object>
  <object id="8" name="fruit" gid="2" x="150" y="100" width="48" height="48"/>
 </objectgroup>
</map>
"""

MAP_A_NO_MOVE_XML = MAP_A_XML.replace(
    """ <objectgroup id="4" name="move">
  <object id="2" name="exit" x="0" y="0" width="48" height="48"/>
  <object id="3" name="spawn" x="96" y="120"/>
 </objectgroup>
""",
    """ <objectgroup id="4" name="move">
  <object id="3" name="spawn" x="96" y="120"/>
 </objectgroup>
""",
)

MAP_B_XML = """<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" tiledversion="1.10.2" orientation="orthogonal" renderorder="right-down" width="4" height="3" tilewidth="48" tileheight="48" infinite="0" nextlayerid="9" nextobjectid="20">
 <tileset firstgid="1" name="tiles" tilewidth="48" tileheight="48" tilecount="2" columns="2">
  <image source="tiles.png" width="96" height="48"/>
 </tileset>
 <layer id="1" name="background" width="4" height="3">
  <data encoding="csv">1,1,1,1,1,1,1,1,1,1,1,1</data>
 </layer>
 <objectgroup id="3" name="move">
  <object id="1" name="spawn" x="24" y="96"/>
  <object id="2" name="back" x="96" y="0" width="48" height="48"/>
 </objectgroup>
 <objectgroup id="4" name="npc">
  <object id="3" name="Smith" x="120" y="96"/>
 </objectgroup>
</map>
"""

WIDGET_XML = """<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" tiledversion="1.10.2" orientation="orthogonal" renderorder="right-down" width="20" height="12" tilewidth="32" tileheight="32" infinite="0" nextlayerid="5" nextobjectid="20">
 <imagelayer id="1" name="background">
  <image source="bg.png" width="640" height="360"/>
 </imagelayer>
 <layer id="3" name="floor" width="20" height="12">
  <data encoding="csv">0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data>
 </layer>
 <objectgroup id="2" name="buttons">
  <object id="1" name="row" x="50" y="20" width="300" height="50"/>
  <object id="2" name="panel" x="50" y="80" width="300" height="120"/>
  <object id="3" name="missing" x="0" y="0" width="10" height="10"/>
 </objectgroup>
</map>
"""


@pytest.fixture
def assets(tmp_path: Path):
    _save_png(
        tmp_path / "tiles.png",
        (96, 48),
        [
            ((0, 0, 48, 48), (40, 160, 60, 255)),
            ((48, 0, 96, 48), (120, 80, 200, 255)),
        ],
    )
    _save_png(
        tmp_path / "bg.png",
        (640, 360),
        [
            ((0, 0, 640, 360), (20, 30, 60, 255)),
            ((10, 10, 50, 50), (200, 180, 60, 255)),
        ],
    )
    _save_png(
        tmp_path / "actor.png",
        (16, 32),
        [
            ((0, 0, 16, 32), (230, 230, 240, 255)),
            ((4, 2, 12, 8), (40, 40, 60, 255)),
        ],
    )

    (tmp_path / "map_a.tmx").write_text(MAP_A_XML, "utf-8")
    (tmp_path / "map_a_no_move.tmx").write_text(MAP_A_NO_MOVE_XML, "utf-8")
    (tmp_path / "map_b.tmx").write_text(MAP_B_XML, "utf-8")
    (tmp_path / "widgets.tmx").write_text(WIDGET_XML, "utf-8")

    drawing = StaticCharacterDrawing(tmp_path / "actor.png")
    avatar = Drawing(tmp_path / "actor.png")

    def player(coordinate=None) -> PlayerSpec:
        return PlayerSpec(
            unique_name="Reid",
            display_name="Reid",
            character_drawing=drawing,
            avatar=avatar,
            coordinate_override=coordinate,
        )

    return {
        "dir": tmp_path,
        "map_a": tmp_path / "map_a.tmx",
        "map_a_no_move": tmp_path / "map_a_no_move.tmx",
        "map_b": tmp_path / "map_b.tmx",
        "widget_tmx": tmp_path / "widgets.tmx",
        "player_drawing": tmp_path / "actor.png",
        "player": player,
    }
