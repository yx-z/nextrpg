import json
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

import pytest

from nextrpg import (
    GameSaveMeta,
    SaveError,
    SaveStore,
    SaveVersionError,
    UnknownSaveTypeError,
    decode,
    encode,
    register_enum,
    registered_save_types,
    savable,
)


@dataclass
class Point:
    x: int = 0
    y: int = 0


@savable("test.point")
@dataclass
class SavedPoint:
    x: int = 0
    y: int = 0
    tags: list[str] = field(default_factory=list)


@savable("test.custom")
class Custom:
    def __init__(self, name: str, count: int = 1) -> None:
        self.name = name
        self.count = count

    def to_save(self):
        return {"name": self.name, "count": self.count}

    @classmethod
    def from_save(cls, data):
        return cls(data["name"], data["count"])


@savable("test.versioned", version=2)
@dataclass
class Versioned:
    value: int
    label: str = ""

    @classmethod
    def migrate(cls, data, from_version):
        if from_version == 1:
            return {"value": data["old_value"] * 2, "label": "migrated"}
        return data


class Mood(Enum):
    HAPPY = auto()
    SAD = auto()


register_enum(Mood, "test.mood")


class Unregistered(Enum):
    A = auto()


def test_savable_dataclass_auto_methods():
    p = SavedPoint(3, 4, ["a", "b"])
    assert p.to_save() == {"x": 3, "y": 4, "tags": ["a", "b"]}
    assert SavedPoint.from_save({"x": 1, "y": 2, "tags": []}) == SavedPoint(1, 2, [])
    assert "test.point" in registered_save_types()


def test_savable_custom_methods():
    c = Custom("sword", 2)
    restored = decode(encode(c))
    assert isinstance(restored, Custom)
    assert (restored.name, restored.count) == ("sword", 2)


def test_savable_requires_dataclass_or_custom_methods():
    with pytest.raises(TypeError):
        @savable("test.bad")
        class Bad:
            pass


def test_encode_decode_primitives_and_containers():
    value = {
        "none": None,
        "bool": True,
        "int": 3,
        "float": 1.5,
        "str": "hi",
        "tuple": (1, "two"),
        "nested": [SavedPoint(1, 2), {"k": [3]}],
        "bytes": b"\x00\x01hello",
        "path": Path("a/b.txt"),
    }
    decoded = decode(encode(value))
    assert decoded["none"] is None
    assert decoded["tuple"] == [1, "two"]
    assert decoded["nested"][0] == SavedPoint(1, 2)
    assert decoded["bytes"] == b"\x00\x01hello"
    assert decoded["path"] == Path("a/b.txt")
    assert isinstance(decoded["path"], Path)


def test_encode_non_string_keys_uses_map():
    inventory = {Mood.HAPPY: 2, Mood.SAD: 1}
    encoded = encode(inventory)
    assert "$map" in encoded
    assert decode(encoded) == inventory


def test_decode_errors():
    with pytest.raises(UnknownSaveTypeError):
        decode({"$type": "does.not.exist", "data": {}})
    with pytest.raises(UnknownSaveTypeError):
        decode({"$enum": "does.not.exist", "name": "A"})
    with pytest.raises(SaveError):
        decode({"$mystery": 1})
    with pytest.raises(SaveError):
        encode(object())
    with pytest.raises(SaveError):
        encode(float("nan"))
    with pytest.raises(SaveError):
        decode({"$enum": "test.mood", "name": "ANGRY"})


def test_save_id_collision_is_reported():
    with pytest.raises(SaveError):
        @savable("test.point")
        class Duplicate:
            pass


def test_store_roundtrip_meta_and_delete(tmp_path):
    store = SaveStore("slot1", tmp_path)
    assert not store.exists()
    assert store.load(SavedPoint) is None
    assert store.meta() is None

    original = SavedPoint(7, 8, ["x"])
    meta = store.save(original, label="my save")
    assert store.exists()
    assert meta.slot == "slot1"
    assert meta.label == "my save"
    assert meta.save_id == "test.point"
    assert meta.save_time_str == meta.saved_at.replace("T", " ")[:19]
    assert store.save_path.exists()
    assert store.meta_path.exists()

    loaded = store.load(SavedPoint)
    assert loaded == original
    loaded_meta = store.load(GameSaveMeta)
    assert loaded_meta == meta
    assert SaveStore("other", tmp_path).load(SavedPoint) is None

    store.delete()
    assert not store.exists()
    assert not store.slot_directory.exists()


def test_store_wrong_type_and_corruption(tmp_path):
    store = SaveStore("s", tmp_path)
    store.save(SavedPoint(1, 2))
    with pytest.raises(SaveError):
        store.load(Custom)
    store.save_path.write_text("{not json", "utf-8")
    with pytest.raises(SaveError):
        store.load(SavedPoint)
    # Corrupt metadata is ignored (slot shows as empty) rather than crashing.
    store.meta_path.write_text("[]", "utf-8")
    assert store.meta() is None


def test_store_version_error_without_migrate(tmp_path):
    store = SaveStore("v", tmp_path)
    store.save(Custom("a"))
    envelope = json.loads(store.save_path.read_text("utf-8"))
    envelope["version"] = 99
    store.save_path.write_text(json.dumps(envelope), "utf-8")
    with pytest.raises(SaveVersionError):
        store.load(Custom)


def test_store_migration(tmp_path):
    store = SaveStore("mig", tmp_path)
    envelope = {
        "format": 1,
        "id": "test.versioned",
        "version": 1,
        "data": encode({"old_value": 21}),
    }
    store._write_json(store.save_path, envelope)
    loaded = store.load(Versioned)
    assert loaded == Versioned(42, "migrated")
