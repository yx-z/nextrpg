from enum import auto

from nextrpg import (
    BaseItemKey,
    Drawing,
    Inventory,
    Item,
    ItemConfig,
    decode,
    encode,
)
from nextrpg.gpu import Surface


class ItemKey(BaseItemKey):
    FRUIT = auto()
    SWORD = auto()


def test_item_config_lookup_and_icon():
    icon = Drawing(Surface((8, 8)))
    fruit = Item(ItemKey.FRUIT, "fruit", icon=icon)
    sword = Item(ItemKey.SWORD, "sword")
    cfg = ItemConfig((fruit,))
    assert cfg.get(ItemKey.FRUIT) is fruit
    assert cfg.get(ItemKey.SWORD) is None
    assert cfg.get_icon(ItemKey.FRUIT) is icon
    assert cfg.get_icon(ItemKey.SWORD) is None
    assert set(cfg.item_dict) == {ItemKey.FRUIT}

    added = cfg.with_item(sword)
    assert len(cfg.items) == 1
    assert len(added.items) == 2
    assert added.get(ItemKey.SWORD) is sword
    assert len(cfg.with_item((sword,)).items) == 2


def test_inventory_add_remove_count():
    inv = Inventory()
    assert len(inv) == 0
    assert ItemKey.FRUIT not in inv
    inv.add(ItemKey.FRUIT)
    inv.add(ItemKey.FRUIT, 2)
    assert inv.count(ItemKey.FRUIT) == 3
    assert ItemKey.FRUIT in inv
    assert list(inv) == [ItemKey.FRUIT]
    inv.remove(ItemKey.FRUIT, 2)
    assert inv.count(ItemKey.FRUIT) == 1
    inv.remove(ItemKey.FRUIT, 5)
    assert inv.count(ItemKey.FRUIT) == 0
    assert ItemKey.FRUIT not in inv
    assert len(inv) == 0
    assert inv.counts == {}


def test_inventory_save_roundtrip_with_enum_keys():
    inv = Inventory()
    inv.add(ItemKey.FRUIT, 2)
    inv.add(ItemKey.SWORD, 1)
    restored = decode(encode(inv))
    assert isinstance(restored, Inventory)
    assert restored.count(ItemKey.FRUIT) == 2
    assert restored.count(ItemKey.SWORD) == 1
