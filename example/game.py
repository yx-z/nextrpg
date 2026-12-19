from example.component.menu import MENU_CONFIG
from example.component.title import title
from example.item.item import ITEM_CONFIG
from example.scene.exterior_scene import exterior_scene
from example.scene.interior_scene import interior_scene
from nextrpg import Config, Game, RpgConfig, TextConfig

TEXT_CONFIG = TextConfig(font="Microsoft JhengHei", size=20, bold=True)
RPG_CONFIG = RpgConfig(item=ITEM_CONFIG)
CONFIG = Config(menu=MENU_CONFIG, rpg=RPG_CONFIG, text=TEXT_CONFIG)
GAME = Game(title, config=CONFIG, maps=(exterior_scene, interior_scene))
