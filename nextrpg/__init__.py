"""nextrpg — a small, immediate-mode 2D RPG engine.

The public API is grouped into four layers:

* **authoring specs** — frozen dataclasses such as :class:`MapSpec`,
  :class:`PlayerSpec`, :class:`NpcSpec`, :class:`EventSpec`, :class:`Config`;
* **runtime** — mutable objects built from specs: :class:`Game`,
  :class:`World`, :class:`MapScene`, :class:`Character`, :class:`Panel`;
* **story DSL** — :func:`story`, :func:`cutscene`, commands such as
  :func:`wait` / :func:`fade_out_character` and dialogue syntax;
* **support** — geometry, colors, drawing, audio, items, saving.
"""

from __future__ import annotations

__version__ = "0.2.0"

# -- geometry & color --------------------------------------------------------
# -- audio -------------------------------------------------------------------
from nextrpg.audio import (
    Audio,
    MusicSpec,
    Sound,
    SoundSpec,
    current_audio,
    play_music,
    stop_music,
)

# -- characters --------------------------------------------------------------
from nextrpg.character import (
    Character,
    CharacterSpec,
    EventSpec,
    NpcEventStartMode,
    NpcSpec,
    PathWalk,
    PlayerSpec,
    coerce_event_spec,
)
from nextrpg.color import BLACK, BLUE, GREEN, RED, TRANSPARENT, WHITE, Color

# -- configuration -----------------------------------------------------------
from nextrpg.config import (
    AudioConfig,
    CharacterConfig,
    Config,
    CutsceneConfig,
    DebugConfig,
    KeyCodes,
    KeyConfig,
    MapConfig,
    MenuConfig,
    RpgConfig,
    SaveConfig,
    SayConfig,
    TextConfig,
    TransitionConfig,
    WindowConfig,
    config,
    using_config,
)

# -- drawing -----------------------------------------------------------------
from nextrpg.drawing import (
    Canvas,
    CharacterDrawing,
    Drawing,
    RpgMakerCharacterDrawing,
    StaticCharacterDrawing,
    Text,
    TextLayout,
    blur_surface,
    load_surface,
)

# -- engine / state ----------------------------------------------------------
from nextrpg.engine import Scene, SceneFactory, World, draw_debug_overlay

# -- game loop ---------------------------------------------------------------
from nextrpg.game import Game
from nextrpg.geometry import (
    ORIGIN,
    ZERO_SIZE,
    Anchor,
    Coordinate,
    Direction,
    Padding,
    Rect,
    Size,
    Vec2,
    clamp,
    ease_out,
    lerp,
    place,
    point_in_polygon,
    polygon_intersects_rect,
    screen_area,
    screen_center,
    screen_size,
)

# -- input -------------------------------------------------------------------
from nextrpg.input import (
    InputEvent,
    KeyDown,
    KeyUp,
    MouseDown,
    MouseMove,
    QuitRequested,
    WindowResized,
    is_key,
)

# -- items -------------------------------------------------------------------
from nextrpg.items import BaseItemKey, Inventory, Item, ItemConfig

# -- maps --------------------------------------------------------------------
from nextrpg.map import (
    MAP_FACTORIES,
    MapFactory,
    MapMove,
    MapScene,
    MapSpec,
    TileMap,
    center_player,
    load_tilemap,
    map_scene,
)

# -- saving ------------------------------------------------------------------
from nextrpg.save import (
    FORMAT_VERSION,
    GameSaveMeta,
    Savable,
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
from nextrpg.state import GameSave, GameState, NpcSnapshot

# -- story DSL ---------------------------------------------------------------
from nextrpg.story import (
    DISMISS_EVENT,
    AvatarPosition,
    Effect,
    FadeOutCharacter,
    Letterbox,
    Say,
    StoryCompileError,
    StoryRunner,
    Wait,
    command,
    cutscene,
    fade_out_character,
    say,
    story,
    transform_story,
    wait,
)

# -- widgets -----------------------------------------------------------------
from nextrpg.widgets import (
    AddChildWidget,
    Button,
    ButtonSpec,
    GoTo,
    MenuOverlay,
    Panel,
    PanelScene,
    PanelSpec,
    QuitGame,
    ReplaceWidget,
    ScrollDirection,
    Widget,
    WidgetLoader,
)


def clear_caches() -> None:
    """Drop cached fonts, surfaces, text layouts, tile maps and widget TMX.

    :meth:`Game.close` calls this after ``pygame.quit()``. Call it yourself
    after quitting pygame manually if you keep using nextrpg in the same
    process (fonts and display-format surfaces are invalidated by the quit).
    """
    from nextrpg.drawing import clear_caches as _clear_drawing_caches
    from nextrpg.map import clear_tilemap_cache
    from nextrpg.widgets import clear_widget_cache

    _clear_drawing_caches()
    clear_tilemap_cache()
    clear_widget_cache()


__all__ = [
    "__version__",
    # color
    "Color",
    "BLACK",
    "WHITE",
    "RED",
    "GREEN",
    "BLUE",
    "TRANSPARENT",
    # geometry
    "Vec2",
    "Coordinate",
    "ORIGIN",
    "Size",
    "ZERO_SIZE",
    "Rect",
    "Anchor",
    "Direction",
    "Padding",
    "clamp",
    "lerp",
    "ease_out",
    "place",
    "point_in_polygon",
    "polygon_intersects_rect",
    "screen_size",
    "screen_area",
    "screen_center",
    # config
    "Config",
    "WindowConfig",
    "KeyConfig",
    "KeyCodes",
    "TextConfig",
    "SayConfig",
    "CutsceneConfig",
    "CharacterConfig",
    "MapConfig",
    "MenuConfig",
    "TransitionConfig",
    "AudioConfig",
    "SaveConfig",
    "DebugConfig",
    "RpgConfig",
    "config",
    "using_config",
    # input
    "InputEvent",
    "KeyDown",
    "KeyUp",
    "MouseDown",
    "MouseMove",
    "WindowResized",
    "QuitRequested",
    "is_key",
    # drawing
    "Drawing",
    "Canvas",
    "Text",
    "TextLayout",
    "CharacterDrawing",
    "StaticCharacterDrawing",
    "RpgMakerCharacterDrawing",
    "blur_surface",
    "load_surface",
    # audio
    "Audio",
    "MusicSpec",
    "SoundSpec",
    "Sound",
    "current_audio",
    "stop_music",
    "play_music",
    # items
    "BaseItemKey",
    "Item",
    "ItemConfig",
    "Inventory",
    # save
    "FORMAT_VERSION",
    "Savable",
    "savable",
    "register_enum",
    "registered_save_types",
    "encode",
    "decode",
    "SaveError",
    "SaveVersionError",
    "UnknownSaveTypeError",
    "GameSaveMeta",
    "SaveStore",
    "GameState",
    "NpcSnapshot",
    "GameSave",
    # story
    "DISMISS_EVENT",
    "StoryCompileError",
    "Effect",
    "Wait",
    "Letterbox",
    "FadeOutCharacter",
    "AvatarPosition",
    "Say",
    "command",
    "say",
    "wait",
    "fade_out_character",
    "transform_story",
    "story",
    "cutscene",
    "StoryRunner",
    # characters
    "NpcEventStartMode",
    "EventSpec",
    "coerce_event_spec",
    "CharacterSpec",
    "PlayerSpec",
    "NpcSpec",
    "PathWalk",
    "Character",
    # engine
    "Scene",
    "SceneFactory",
    "World",
    "draw_debug_overlay",
    # map
    "TileMap",
    "load_tilemap",
    "MapMove",
    "MapSpec",
    "MAP_FACTORIES",
    "MapFactory",
    "map_scene",
    "MapScene",
    "center_player",
    # widgets
    "ScrollDirection",
    "ButtonSpec",
    "PanelSpec",
    "AddChildWidget",
    "ReplaceWidget",
    "GoTo",
    "QuitGame",
    "WidgetLoader",
    "Widget",
    "Button",
    "Panel",
    "PanelScene",
    "MenuOverlay",
    # game
    "Game",
    "clear_caches",
]
