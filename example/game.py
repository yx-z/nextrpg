from example.component.menu import MENU_CONFIG
from example.component.title import title
from example.item.item import ITEM_CONFIG

# Import both maps so their @map_scene registrations exist for save loading.
from example.scene import exterior_scene as _exterior_scene  # noqa: F401
from example.scene import interior_scene as _interior_scene  # noqa: F401
from nextrpg import Config, Game, RpgConfig, TextConfig

TEXT_CONFIG = TextConfig(font="Microsoft JhengHei", size=20, bold=True)
RPG_CONFIG = RpgConfig(item=ITEM_CONFIG)
CONFIG = Config(menu=MENU_CONFIG, rpg=RPG_CONFIG, text=TEXT_CONFIG)
GAME = Game(title, config=CONFIG)
