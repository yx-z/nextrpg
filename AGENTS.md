# AGENTS.md — working rules for nextrpg

Guidance for anyone (human or AI agent) changing this repository. Read this
before editing code.

## Code style (non-negotiable preferences)

1. **Immutability first.** Prefer immutable values and value objects; never
   mutate shared state in place when a new value can be returned instead.
   Runtime-only mutable objects (GPU textures, FBOs, connection handles) are
   the exception and stay behind a small encapsulation.
2. **Functional programming style.** Small pure functions, explicit data flow,
   no hidden globals, no monkey-patching, no side effects in helpers. Return
   results instead of mutating out-parameters.
3. **Persistent/hashable collections.** Prefer `frozendict`, `frozenset` and
   `tuple` over `list`/`set`/`dict` in specs, configs, defaults and any value
   that crosses an API boundary. Use `list`/`dict` only where mutation is the
   point (e.g. transient builders inside a rendering pass).
4. **`Final` variables.** Mark module constants and never-reassigned bindings
   with `typing.Final` (and `ClassVar` for class-level constants).
5. **Complete type hints.** Every function, method, property and attribute has
   a type annotation; check with `mypy` and `pyright`. No bare `Any` unless the
   data is genuinely dynamic (e.g. the story DSL, GPU ctypes); locally
   `cast(...)` at the boundary instead of leaking `Any` outward.
6. **Keep this file current.** When a rule or workflow changes, update
   `AGENTS.md` in the same change.
7. **Small, clean, modular files.** Human-readable names, short functions,
   cohesive modules; split a module once it grows past ~500 lines. Current
   known oversize modules to split when touched: `nextrpg/drawing.py`,
   `nextrpg/story.py`, `nextrpg/map.py`, `nextrpg/gpu.py`,
   `nextrpg/widgets.py`, `nextrpg/game.py`.
8. **Strong domain types.** Use `enum.Enum` / `datetime` / `Path` / dedicated
   frozen dataclasses (`Size`, `Vec2`, `Rect`, `Color`, `Direction`, ...) rather
   than raw `int`/`float`/`str` flags and timestamps.
9. **Declarative iteration.** Use list/set/dict comprehensions, generator
   expressions and `itertools` / `more_itertools` helpers instead of manual
   accumulator loops.
10. **Flat control flow.** Avoid nested `for`/`if` pyramids: use
    `for x in filter(...)`, `for x, y in product(...)`, `next(...)`,
    helper predicates and early returns.
11. **No exception-driven control flow.** Model absence and failure with return
    values (`Optional[T]`, result dataclasses, sentinel enums). Reserve
    `raise`/`try` for real API-contract violations and boundary translation.
12. **Modern Python 3.14.** Target Python 3.14: PEP 695 `type` aliases and
    generic syntax (`def f[T](x: T) -> T`), `@dataclass(frozen=True,
    kw_only=True, slots=True)`, `match` statements, `Self`, `pathlib`, etc.
13. **Rich return types.** Prefer returning a meaningful value (a new object,
    a result record, a typed decision) over returning `None` just to signal
    completion; use `None` only for genuine absence (`Optional`).
14. **Frozen keyword-only dataclasses.** Public data records are
    `@dataclass(frozen=True, kw_only=True)` (add `slots=True` where compatible)
    with validation in `__post_init__` if needed. Specs never mutate; runtime
    mutable counterparts (`MapScene`, `Character`, windows) are explicit
    separate classes.
15. **Positional vs keyword args.** Use `*` (keyword-only) for flags/options
    and anything where call-site clarity matters; keep short, obvious
    positional parameters positional-only with `/` where that improves the API.
16. **No default parameters.** Public functions and methods take no default
    argument values: the caller always passes every argument explicitly, e.g.
    write `def f(x: X | None) -> ...` and call `f(None)`, never
    `x: X | None = None`. This applies to new and edited public API; dataclass
    field defaults (config/spec schemas) and private helpers/external-library
    callback adapters are the only exceptions.
17. **No backward-compatibility burden.** This is a 0.x library: change a
    signature or delete an API outright when the new design is cleaner; update
    all call sites, examples and tests in the same change instead of adding
    compatibility shims or deprecated aliases.
18. **Pure-python latest tooling.** `ruff` for linting/formatting checks,
    `mypy` + `pyright` for types, `pytest` for tests. Target Python 3.14+ only.

## Project constraints

- **Runtime:** desktop only, **pyglet 2.1 (OpenGL 3.3) + Pillow + pytmx** on
  **Python 3.14+**. pygame/SDL and browser/pygbag support are dropped — do not
  reintroduce either.
- **Rendering:** every draw goes through `nextrpg/gpu.py` (`Surface` RGBA
  texture + FBO, pre-multiplied alpha shaders) and `nextrpg/drawing.py`
  (`Canvas`, `Drawing`, `Text`). Never rasterize UI text at low resolution and
  scale it; render at physical pixel scale.
- **Architecture:** `nextrpg` is a library (`__init__.py` re-exports the public
  API). Core modules: geometry, color, config, gpu, drawing, input, audio, tmx,
  save, items, state, story, character, map, engine, widgets, game.
  No module-level globals/mutable singletons; `World`/`Scene` own their state.
- **Specs vs runtime:** authoring `*Spec` dataclasses are frozen; `MapSpec.build`
  produces the mutable `MapScene`. Save IDs are explicit via `@savable`.
- **Story DSL:** story functions are compiled from source with `ast`;
  `@story` functions use variable annotations as dialogue (`scene: "hello"`).
  Those files are excluded from strict static checking via file directives —
  do not "fix" the annotations into casts.
- **Small documented exceptions:**
  - `nextrpg/gpu.py`: OpenGL resource handles/buffers must be mutable.
  - `nextrpg/save.py`: `@savable` installs `SAVE_ID`/`SAVE_VERSION`/JSON
    methods dynamically; the decorator is typed generically so it preserves the
    decorated class type.
  - `example/scene/interior_scene.py`, `example/scene/exterior_scene.py`:
    story DSL files; top-of-file `mypy: ignore-errors` + pyright directives and
    `# type: ignore` on string-literal dialogue lines.
  - `nextrpg/tmx.py`: pytmx invokes the loader both as `loader()` and
    `loader(rect, flags)`, so that adapter keeps optional arguments.
  - Known follow-up debt: remaining default arguments in older core helpers
    (drawing/gpu/widgets/story/map) are being removed as those modules are
    touched and split (rule 7).

## Commands

```bash
# tests (headless SDL-less GPU fallback)
PYTHONPATH=. .venv/Scripts/python.exe -m pytest -q

# lint
uvx ruff check nextrpg main.py example test

# type checks (config lives in pyproject.toml)
uvx mypy nextrpg main.py example
uvx pyright
```

Tests must stay green, ruff clean and both type checkers clean after any
change. When editing Windows paths from Git Bash, prefer absolute paths; the
virtualenv is `.venv/Scripts/python.exe`.
