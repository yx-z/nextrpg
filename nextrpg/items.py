"""Items, item definitions and the inventory."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Self

from nextrpg.drawing import Drawing
from nextrpg.save import register_enum, savable


class BaseItemKey(Enum):
    """Base class for game-defined item key enumerations.

    Subclasses register themselves for save encoding automatically (by module
    and class name). For an id that stays stable if the enum is renamed or
    moved, call ``register_enum(ItemKey, "my_game.item_key")`` after defining
    the class.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        register_enum(cls)


@dataclass(frozen=True, slots=True)
class Item:
    key: BaseItemKey
    name: str
    icon: Drawing | None = None
    description: str = ""


@dataclass(frozen=True)
class ItemConfig:
    items: tuple[Item, ...] = ()

    def with_item(self, item: Item | tuple[Item, ...]) -> Self:
        extra = (item,) if isinstance(item, Item) else tuple(item)
        return type(self)(items=self.items + extra)

    @property
    def item_dict(self) -> dict[BaseItemKey, Item]:
        return {item.key: item for item in self.items}

    def get(self, key: BaseItemKey) -> Item | None:
        return self.item_dict.get(key)

    def get_icon(self, key: BaseItemKey) -> Drawing | None:
        item = self.get(key)
        return item.icon if item else None


@savable("nextrpg.inventory")
@dataclass
class Inventory:
    counts: dict[BaseItemKey, int] = field(default_factory=dict)

    def add(self, key: BaseItemKey, quantity: int = 1) -> None:
        new_count = self.counts.get(key, 0) + quantity
        if new_count > 0:
            self.counts[key] = new_count
        else:
            self.counts.pop(key, None)

    def remove(self, key: BaseItemKey, quantity: int = 1) -> None:
        self.add(key, -quantity)

    def count(self, key: BaseItemKey) -> int:
        return self.counts.get(key, 0)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, BaseItemKey) and self.counts.get(key, 0) > 0

    def __iter__(self) -> Iterator[BaseItemKey]:
        return iter(self.counts)

    def __len__(self) -> int:
        return len(self.counts)

    def to_save(self) -> list[list[Any]]:
        return [[key, quantity] for key, quantity in self.counts.items()]

    @classmethod
    def from_save(cls, data: Any) -> Self:
        return cls({key: int(quantity) for key, quantity in data})
