"""Saving and loading.

One protocol, stable identifiers, explicit versions and migrations:

* Decorate a class with :func:`savable` to give it a stable ``SAVE_ID`` and
  automatic (dataclass-field) ``to_save`` / ``from_save`` methods. Define
  those methods yourself for full control.
* Values are encoded into tagged JSON (``$type`` / ``$enum`` / ``$map`` /
  ``$bytes`` / ``$path``) and decoded through the registry — saved files never
  contain import paths and loading never imports code named by the file.
* Bump ``version`` in the decorator and add a ``migrate(data, from_version)``
  classmethod when the shape changes.
* :class:`SaveStore` is a plain synchronous, atomic store with one directory
  per slot and a small :class:`GameSaveMeta` sidecar. No globals, no threads.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from enum import Enum
from math import isfinite
from pathlib import Path
from typing import (
    Any,
    ClassVar,
    Final,
    Protocol,
    Self,
    TypeGuard,
    cast,
    runtime_checkable,
)

FORMAT_VERSION: Final = 1

type JsonValue = (
    None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
)


class SaveError(RuntimeError):
    """Base class for all save/load failures."""


class SaveVersionError(SaveError):
    """A save file has a version that the running game cannot load."""


class UnknownSaveTypeError(SaveError):
    """A saved value references a type id that is not registered."""


@runtime_checkable
class Savable(Protocol):
    SAVE_ID: ClassVar[str]
    SAVE_VERSION: ClassVar[int]

    def to_save(self) -> Any: ...

    @classmethod
    def from_save(cls, data: Any) -> Self: ...


_SAVE_REGISTRY: dict[str, type[Savable]] = {}
_ENUM_REGISTRY: dict[str, type[Enum]] = {}
_ENUM_IDS: dict[type[Enum], str] = {}


def savable[T](save_id: str, version: int = 1) -> Callable[[T], T]:
    """Register a class as savable under a stable ``save_id``.

    The decorated class is returned unchanged (typed as ``T`` so callers keep
    the concrete class type). ``SAVE_ID`` and ``SAVE_VERSION`` are attached at
    runtime; if ``to_save`` / ``from_save`` are not defined on the class,
    dataclass field serialization is generated automatically.
    """
    if not save_id or save_id.startswith("$"):
        raise ValueError(f"Invalid save id {save_id!r}.")

    def decorate(cls: T) -> T:
        cls_type = cast(type, cls)
        existing = _SAVE_REGISTRY.get(save_id)
        if existing is not None and existing is not cls_type:
            raise SaveError(
                f"Save id {save_id!r} is already registered to {existing!r}."
            )
        target = cast(Any, cls_type)
        target.SAVE_ID = save_id
        target.SAVE_VERSION = version
        if "to_save" not in cls_type.__dict__:
            if not is_dataclass(cls_type):
                raise TypeError(
                    f"{cls_type.__name__} must be a dataclass or define to_save()."
                )

            def to_save(self: Any) -> dict[str, Any]:
                return {f.name: getattr(self, f.name) for f in fields(self)}

            target.to_save = to_save
        if "from_save" not in cls_type.__dict__:

            def from_save(cls_: type, data: dict[str, Any]) -> Any:
                return cls_(**data)

            target.from_save = classmethod(from_save)
        _SAVE_REGISTRY[save_id] = cast(type[Savable], cls_type)
        return cls

    return decorate


def register_enum(enum_cls: type[Enum], save_id: str | None = None) -> type[Enum]:
    """Register an Enum type so its members survive a save round-trip.

    Pass an explicit ``save_id`` to keep saves stable if the enum is ever
    renamed or moved. Enums are not mutated (``SAVE_ID`` would become an enum
    member), so the mapping is kept in the save registry instead.
    """
    resolved = save_id or _ENUM_IDS.get(enum_cls) or _default_enum_id(enum_cls)
    existing = _ENUM_REGISTRY.get(resolved)
    if existing is not None and existing is not enum_cls:
        raise SaveError(f"Enum id {resolved!r} is already registered to {existing!r}.")
    _ENUM_REGISTRY[resolved] = enum_cls
    _ENUM_IDS[enum_cls] = resolved
    return enum_cls


def _enum_id(enum_cls: type[Enum]) -> str:
    if (existing := _ENUM_IDS.get(enum_cls)) is not None:
        return existing
    register_enum(enum_cls)
    return _ENUM_IDS[enum_cls]


def _default_enum_id(enum_cls: type[Enum]) -> str:
    return f"{enum_cls.__module__}.{enum_cls.__qualname__}"


def _is_savable(value: object) -> TypeGuard[Savable]:
    return (
        hasattr(type(value), "SAVE_ID")
        and hasattr(type(value), "SAVE_VERSION")
        and callable(getattr(value, "to_save", None))
    )


def registered_save_types() -> dict[str, type]:
    return dict(_SAVE_REGISTRY)


def encode(value: Any) -> JsonValue:
    """Encode a live value into tagged JSON-compatible data."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise SaveError(f"Non-finite float cannot be saved: {value!r}.")
        return value
    if isinstance(value, Path):
        return {"$path": str(value)}
    if isinstance(value, Enum):
        return {"$enum": _enum_id(type(value)), "name": value.name}
    cls = type(value)
    if _is_savable(value):
        save_id = cls.SAVE_ID
        if save_id not in _SAVE_REGISTRY:
            _SAVE_REGISTRY[save_id] = cls
        return {"$type": save_id, "data": encode(value.to_save())}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    if isinstance(value, dict):
        if all(isinstance(k, str) and not k.startswith("$") for k in value):
            return {k: encode(v) for k, v in value.items()}  # type: ignore[misc]
        return {"$map": [[encode(k), encode(v)] for k, v in value.items()]}
    if isinstance(value, (bytes, bytearray)):
        return {"$bytes": base64.b64encode(bytes(value)).decode("ascii")}
    raise SaveError(
        f"Cannot save value of type {cls.__name__}: {value!r}. "
        "Mark the class with @savable and/or return plain data from to_save()."
    )


def decode(value: JsonValue) -> Any:
    """Decode tagged JSON data produced by :func:`encode`."""
    if isinstance(value, dict):
        if "$enum" in value and len(value) == 2:
            enum_id = value["$enum"]
            enum_cls = _ENUM_REGISTRY.get(str(enum_id))
            if enum_cls is None:
                raise UnknownSaveTypeError(
                    f"Enum {enum_id!r} is not registered. Import the module that "
                    "defines it (or call register_enum) before loading."
                )
            name = value["name"]
            try:
                return enum_cls[str(name)]
            except KeyError as exc:
                raise SaveError(
                    f"Enum {enum_id!r} has no member named {name!r}."
                ) from exc
        if "$type" in value and set(value) == {"$type", "data"}:
            save_id = str(value["$type"])
            registered = _SAVE_REGISTRY.get(save_id)
            if registered is None:
                raise UnknownSaveTypeError(
                    f"Save type {save_id!r} is not registered. Import the module "
                    "that defines it before loading."
                )
            payload = decode(value["data"])
            return registered.from_save(payload)
        if "$map" in value and len(value) == 1:
            pairs = cast(list[tuple[JsonValue, JsonValue]], value["$map"])
            return {decode(k): decode(v) for k, v in pairs}
        if "$bytes" in value and len(value) == 1:
            return base64.b64decode(str(value["$bytes"]).encode("ascii"))
        if "$path" in value and len(value) == 1:
            return Path(str(value["$path"]))
        if all(isinstance(k, str) and not k.startswith("$") for k in value):
            return {k: decode(v) for k, v in value.items()}
        raise SaveError(f"Malformed tagged value: {value!r}")
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


# ---------------------------------------------------------------------------
# Save store
# ---------------------------------------------------------------------------


@savable("nextrpg.save_meta")
@dataclass(frozen=True)
class GameSaveMeta:
    """Small sidecar shown in save-slot lists."""

    slot: str
    saved_at: str
    save_id: str = ""
    label: str = ""

    @property
    def save_time_str(self) -> str:
        return self.saved_at.replace("T", " ")[:19]


DEFAULT_SAVE_DIRECTORY = Path.home() / ".nextrpg"


class SaveStore:
    """One save slot backed by a directory of JSON files."""

    FORMAT_VERSION = FORMAT_VERSION

    def __init__(
        self,
        slot: str = "shared",
        directory: Path | str | None = None,
    ) -> None:
        self.slot = slot
        if directory is None:
            directory = DEFAULT_SAVE_DIRECTORY
        self.directory = Path(directory)

    @property
    def slot_directory(self) -> Path:
        return self.directory / self.slot

    @property
    def save_path(self) -> Path:
        return self.slot_directory / "save.json"

    @property
    def meta_path(self) -> Path:
        return self.slot_directory / "meta.json"

    def exists(self) -> bool:
        return self.save_path.exists() or self.meta_path.exists()

    def save(self, value: object, *, label: str = "") -> GameSaveMeta:
        if not _is_savable(value):
            raise SaveError(f"{type(value).__name__} is not savable.")
        envelope = {
            "format": self.FORMAT_VERSION,
            "id": value.SAVE_ID,
            "version": value.SAVE_VERSION,
            "data": encode(value.to_save()),
        }
        meta = GameSaveMeta(
            slot=self.slot,
            saved_at=datetime.now().isoformat(timespec="seconds"),
            save_id=value.SAVE_ID,
            label=label,
        )
        self._write_json(self.save_path, envelope)
        self._write_json(self.meta_path, encode(meta))
        return meta

    def meta(self) -> GameSaveMeta | None:
        if not self.meta_path.exists():
            return None
        try:
            decoded = decode(json.loads(self.meta_path.read_text("utf-8")))
        except (OSError, ValueError, SaveError):
            return None
        return decoded if isinstance(decoded, GameSaveMeta) else None

    def load[M](self, cls: type[M]) -> M | None:
        if issubclass(cls, GameSaveMeta):
            return cast(M | None, self.meta())
        save_id = cast(str | None, getattr(cls, "SAVE_ID", None))
        target_version = cast(int, getattr(cls, "SAVE_VERSION", 1))
        from_save = getattr(cls, "from_save", None)
        if save_id is None or not callable(from_save):
            raise SaveError(f"{cls.__name__} is not savable.")
        if not self.save_path.exists():
            return None
        try:
            envelope = json.loads(self.save_path.read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise SaveError(f"Save slot {self.slot!r} is corrupted: {exc}") from exc
        if not isinstance(envelope, dict) or "id" not in envelope:
            raise SaveError(f"Save slot {self.slot!r} has an unrecognized format.")
        stored_id = envelope["id"]
        if stored_id != save_id:
            raise SaveError(
                f"Slot {self.slot!r} holds {stored_id!r}, not {save_id!r}."
            )
        data: Any = decode(envelope.get("data"))
        saved_version = int(envelope.get("version", 1))
        if saved_version != target_version:
            migrate = getattr(cls, "migrate", None)
            if migrate is None:
                raise SaveVersionError(
                    f"Slot {self.slot!r} was saved with version {saved_version} "
                    f"but {cls.__name__} expects version {target_version} and "
                    "defines no migrate() method."
                )
            data = migrate(data, saved_version)
        return cast(M, from_save(data))

    def delete(self) -> None:
        for path in (self.save_path, self.meta_path):
            path.unlink(missing_ok=True)
        try:
            self.slot_directory.rmdir()
        except OSError:
            pass

    def __repr__(self) -> str:
        return f"SaveStore(slot={self.slot!r}, directory={str(self.directory)!r})"

    @staticmethod
    def _write_json(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, path)
