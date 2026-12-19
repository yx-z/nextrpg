# nextrpg

![Python ≥3.14](https://img.shields.io/badge/python-%E2%89%A53.14-blue.svg)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
[![codecov](https://codecov.io/gh/yx-z/nextrpg/graph/badge.svg)](https://app.codecov.io/gh/yx-z/nextrpg)

Build your next RPG (Role Playing Game). Write story and events in plain Python,
draw maps in [Tiled](https://www.mapeditor.org/), and let small frozen specs build
the mutable game world.

```bash
pip install nextrpg
```

> Requires Python 3.14+. Runtime dependencies are only `pyglet` (OpenGL
> rendering and audio), `pillow` (image/font rasterization) and `pytmx` (Tiled
> maps). Desktop-only — there is no browser build.

## How it is put together

```
Authoring  ──►  Build  ──►  World  ──►  Renderer
@story /        MapSpec      MapScene     Canvas
@map_scene      .build()     World.tick   (immediate mode)
@cutscene                    Scene stack  Drawing / Text
Tiled .tmx      PlayerSpec   Save / load
```

- **Authoring** — `@story` functions and `@map_scene` factories compile once, at
  import time, into plain Python generators. No AST tricks at runtime.
- **Build** — `MapSpec`, `PlayerSpec`, `NpcSpec`, `EventSpec` are frozen
  dataclasses. `MapSpec.build()` turns a spec into a mutable `MapScene` exactly
  once, when the scene is entered. `@map_scene("id")` returns a tagged
  `MapFactory` value; pass the factories to `Game(..., maps=(...))` so saves can
  rebuild them.
- **World** — `World` owns the scene stack, the `maps` table, audio, config and
  logging. Transitions are ordinary overlay `Scene`s on the stack.
- **Renderer** — immediate-mode `Canvas` over a GPU/OpenGL backend (`nextrpg.gpu`,
  built on pyglet): every surface is an RGBA texture, shapes and rounded
  rectangles are signed-distance shaders, sprites are textured quads, text is
  rasterized with Pillow and the Gaussian blur is a two-pass shader. No
  module-level globals: configuration is explicit, reached through
  `world.config` (also stored on a scene as `scene.config`).

## Quick start

```python
from pathlib import Path

from nextrpg import (
    DISMISS_EVENT,
    Game,
    GameState,
    MapSpec,
    MusicSpec,
    NpcSpec,
    PlayerSpec,
    Scene,
    StaticCharacterDrawing,
    map_scene,
    story,
)

HERE = Path(__file__).parent
PLAYER = PlayerSpec(
    unique_name="Reid",
    character_drawing=StaticCharacterDrawing(HERE / "reid.png"),
)


@story
def greet(player, npc, scene, state):
    npc: "Nice to meet you! What's your name?"
    player: f"Hello {npc.name}! I am {player.name}."
    return DISMISS_EVENT


@map_scene("home")
def home(player, state) -> MapSpec:
    return MapSpec(
        tmx=HERE / "home.tmx",
        player=player,
        npc=NpcSpec(unique_name="Gale", event=greet),
        music=MusicSpec(HERE / "bgm.mp3"),
    )


def entry() -> Scene:
    return home(PLAYER, GameState()).build()


game = Game(entry, maps=(home,))
game.start()
```

`Game(entry, maps=...)` accepts a `Scene` or a callable returning one (called
with the `World` if it requires a positional argument, otherwise with no
arguments); the entry callable may return a `(Scene, GameState)` pair. The
`maps` iterable holds the `@map_scene` factories that `GameSave.restore` uses to
rebuild a saved map. `game.start()` runs the desktop loop; `game.tick(dt)` and
`game.post_event(event)` drive it from tests.

## Menus and panels

Menus are declarative: a `PanelSpec` names a rectangle from a Tiled map and
lays its buttons out inside it. A button's `on_click` can be an action value
(`GoTo`, `QuitGame`, `AddChildWidget`, `ReplaceWidget`) or a callback taking
`(button, state)` (or fewer arguments if unused).

```python
from nextrpg import AddChildWidget, ButtonSpec, GoTo, PanelScene, PanelSpec, QuitGame, ScrollDirection

def title(world):
    return PanelScene.from_tmx(
        TMX_DIR / "title.tmx",
        PanelSpec(
            "buttons",
            direction=ScrollDirection.HORIZONTAL,
            widgets=(
                ButtonSpec("start", GoTo(start_game)),
                ButtonSpec("load", open_save_panel(load_game)),
                ButtonSpec("exit", QuitGame()),
            ),
        ),
        style=world.config.text,
        background="background",
    )
```

`open_save_panel(click_slot)` is an ordinary function returning a click
callback that returns `AddChildWidget(save_panel(...))`; saving from a slot
returns `ReplaceWidget(save_slot_button(...))` to refresh that one button.
The complete version lives in [example/component/](example/component/).

## Story DSL

Inside a `@story` function, an annotated string is lowered into a `say` effect:

```python
@story
def intro(player, npc, scene, state) -> None:
    npc: "Interior Scene"          # speaker name (npc.display_name)
    scene["Interior Scene"]: Text("Greetings!", style) + Text("...", style)
    player[AvatarPosition.RIGHT]: f"Hello {npc.name}! I am {player.name}."
```

- `target: "message"` speaks; `target[options]: "message"` passes options
  (avatar placement, custom style, drawing, reveal speed).
- A bare call to a command (`wait(1.0)`, `fade_out_character(npc)`) or to another
  `@story` function (`yield from`) runs automatically.
- `@cutscene` wraps the function in a persistent letterbox.

Everything is compiled with `inspect.getsourcelines` + `ast` when the module is
imported, so line numbers stay correct; using a lambda or `exec`-generated
function raises `StoryCompileError` immediately.

## Tiled conventions

The default `MapConfig` recognises these layers/classes:

| Role | Default layer name | Notes |
| --- | --- | --- |
| Background tiles | `background` | Static tiles are merged into one surface; animated tiles are updated per frame. |
| Foreground tiles | `foreground` | Rendered and y-sorted together with characters. |
| Above tiles | `above_character` | Drawn last, on top of characters. |
| Collision | `collision` | Tile `collider` property or object group (rects and polygons). |

Object groups carry gameplay data: `npc` objects become NPCs (points, polygons,
rectangles or tile objects), `move` objects are paired through `MapMove`:

```python
MapMove(to_object="to_interior", from_object="from_exterior", to_map=interior_scene)
```

`from_object` is the trigger in the current map, `to_object` is the spawn point
in the destination map.

### Movement and facing

Characters move and face in 8 directions (`Direction.UP_RIGHT`,
`DOWN_LEFT`, ...) using the four movement keys:

- Hold two axes (e.g. right + down) for diagonal movement. Diagonal
  `Direction.delta` vectors are normalized to unit length, so diagonal walking
  covers the same pixels per second as walking straight.
- When one axis of a diagonal step is blocked, the character slides along the
  wall on the free axis; blocked on both axes it stops.
- `Direction.from_delta(dx, dy)` turns input signs into a direction (the most
  recently pressed key decides each axis), and `Direction.towards(a, b)` snaps a
  vector to the nearest of 8 sectors. `Direction.is_diagonal` is true for the
  four diagonals; `opposite` covers all 8.
- Confirm events test the full facing vector (projection onto `direction.delta`),
  so an NPC diagonally in front can be talked to while facing it diagonally.
- A 4-row RPG Maker character sheet maps diagonals to the horizontal row of
  their left/right component (`Direction.row`: `DOWN_LEFT`/`UP_LEFT` use the
  left row, `DOWN_RIGHT`/`UP_RIGHT` the right row).

## Configuration

`Config` is immutable and passed once to `Game`. There is no ambient or global
config: the active config is `world.config`, and a scene entered into the world
keeps a reference as `scene.config` (and can reach everything else through
`scene.world`: `world.audio`, `world.maps`, `world.config.character`, ...).
Tools and tests simply construct the `Config`/`World` they need and pass it
explicitly.

```python
CONFIG = Config(
    window=WindowConfig(title="nextrpg demo", size=Size(1280, 720)),
    text=TextConfig(font="Microsoft JhengHei", size=20, bold=True),
    menu=MenuConfig(build=menu_widget, tmx=TMX_DIR / "menu.tmx"),
    rpg=RpgConfig(item=ITEM_CONFIG),
)
```

### Window, scaling and fullscreen

`WindowConfig.size` is the **logical** resolution the game is laid out in.
Resizing the window (or toggling fullscreen) never changes that logical size:
the logical frame is mapped onto the window with its aspect ratio preserved,
centred and letterboxed with `WindowConfig.background`; mouse events are mapped
back into logical pixels, so buttons and Tiled coordinates keep working.

Text stays sharp at any window size and display scaling:

- On Windows the process becomes per-monitor DPI aware before the window opens,
  so the OS never bitmap-stretches the framebuffer. The initial window is grown
  by the system DPI scale (clamped to the desktop work area).
- When the window is larger than the logical size, rendering targets a native
  resolution surface (`Canvas(scale=...)`) instead of upscaling a small frame:
  shapes, positions and **font pixel sizes** are scaled before rasterization, so
  glyphs are drawn at full native pixels and only blitted 1:1 to the window.
  At exactly the logical size the world renders straight onto the window.
- Artwork can ship a high-resolution `@2x` / `@3x` sibling next to the image a
  Tiled layer references (`title.png` → `title@3x.jpg`). `WidgetLoader` picks
  it up automatically and draws it into the layer's logical box;
  `Drawing(path, logical_size=Size(1280, 720))` does the same for standalone
  images. On a high-DPI window the full-resolution art is resampled straight
  to the native target instead of upscaling the small image.

Press **F1** to toggle fullscreen (`KeyConfig.fullscreen_toggle`) and **F2** to
toggle the FPS readout in the window title (`KeyConfig.fps_toggle`);
`WindowConfig.show_fps_in_title=True` turns the readout on from the start.

Fonts are resolved through the system font registry (Windows) and rasterized
by Pillow, so asking for `bold=True` picks the real bold face (e.g. `msjhbd.ttc`
for Microsoft JhengHei) instead of synthetically emboldening the light face; a
file path can also be passed as `TextConfig.font`.

## Saving and loading

Mark state with `@savable("id", version=1)`; dataclasses get `to_save`/`from_save`
generated automatically. `SaveStore` writes one JSON file per slot plus a
metadata sidecar, atomically.

```python
save = GameSave.create(scene, state)      # needs scene.spec.map_id
SaveStore("0").save(save)

meta = SaveStore("0").load(GameSaveMeta)
scene, state = SaveStore("0").load(GameSave).restore(config, maps=world.maps)
```

`GameSave.restore(config, maps=...)` rebuilds the map through the matching
factory in `maps` (the `world.maps` built from `Game(..., maps=...)`) and then
restores the player position, NPC snapshots, inventory and savable story state.
Use `@savable` on a story class (with `to_save`/`from_save`) to persist event
progress such as how many times you've talked to an NPC.

## Debug overlay

Press **F3** (configurable via `KeyConfig.debug_toggle`) to show FPS, the current
scene stack and the recent log lines. `Event ... started` / `dismissed` entries
are recorded automatically.

## Example

The full example game lives in [example/](example/):

```bash
python main.py        # desktop window (same as python example/local_main.py)
```

- [example/game.py](example/game.py) — config and `Game` entry point
- [example/scene/interior_scene.py](example/scene/interior_scene.py) — dialogue DSL,
  cutscene, stateful NPC, collision trigger
- [example/scene/exterior_scene.py](example/scene/exterior_scene.py) — item pickup
  and `MapMove` transition
- [example/component/](example/component/) — title screen, save slots and the
  in-game menu overlay

Bring up Tiled map editor...

![Tiled](example/screenshot/tiled.png)

And turn your Python code into a game scene:

```python
npc: "Nice to meet you! What's your name?"
player[AvatarPosition.RIGHT]: f"Hello {npc.name}! I am {player.name}."
```

![interior](example/screenshot/interior.png)

Plus, the debug information is just one-click away (by default, F3).

![Debug](example/screenshot/debug.png)

## Screenshots

![title](example/screenshot/title.png)

![exterior](example/screenshot/exterior.png)

![menu](example/screenshot/menu.png)

## Development

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. python -m pytest -q
```

The test suite sets `NEXTRPG_HEADLESS=1` in `test/conftest.py`, which makes
`Game` use a hidden 1×1 window with a real offscreen OpenGL context (the same
shaders, framebuffers and pixel readback as the visible window).

### Performance notes

The renderer is built to stay cheap per frame:

- Everything draws through OpenGL 3.3 shaders on texture-backed framebuffers:
  one batched quad per image/glyph, one SDF quad per rounded rectangle/circle,
  and no per-pixel CPU work in the engine.
- Static background tiles are baked into one GPU texture per layer and only
  the visible viewport region is blitted.
- Foreground tiles are pre-sorted by their bottom edge; each frame they are
  merged with the few visible characters instead of re-sorting the whole map,
  and off-screen tiles are culled.
- Uploaded surfaces are premultiplied once; blending is `ONE, ONE_MINUS_SRC_ALPHA`
  so faded/translucent sprites need no per-draw copies.
- Rendered text glyphs and layouts are LRU-cached, and high-DPI canvases
  rasterize glyphs at native pixel size instead of upscaling bitmaps.
- At the logical `WindowConfig.size` the world renders directly into the
  window-sized target; resized/fullscreen windows render to a native-resolution
  target and composite it 1:1 with letterbox bars (no CPU scaling).
- The menu overlay backdrop is snapshotted and blurred once per open (and
  rebuilt on resize): `blur_surface` runs a true separable Gaussian in two
  fragment-shader passes (up to 48 taps per side, sigma = radius / 2).
- The dialogue bubble's body + slanted tail are built at native pixel scale,
  cached while the geometry is unchanged, and tinted from a single mask so
  translucent bubble colours never double-blend at the tail seam.

`nextrpg.clear_caches()` (called by `Game.close()`) drops textures, font and
layout caches, parsed maps and shader objects so a new `Game` can be created in
the same process after its window context is destroyed.
