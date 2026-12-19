from enum import auto
from pathlib import Path

from nextrpg import BaseItemKey, Drawing, Item, ItemConfig

ICON_DIR = Path(__file__).resolve().parent.parent / "icon"


class ItemKey(BaseItemKey):
    FRUIT = auto()


ITEMS = (
    Item(ItemKey.FRUIT, "fruit", icon=Drawing(ICON_DIR / "fruit.png")),
)
ITEM_CONFIG = ItemConfig(items=ITEMS)
