import pygame
from pygame import Surface

from nextrpg import (
    AddChildWidget,
    ButtonSpec,
    Color,
    Config,
    GoTo,
    KeyDown,
    MenuConfig,
    MenuOverlay,
    MouseDown,
    MouseMove,
    Panel,
    PanelScene,
    PanelSpec,
    QuitGame,
    Rect,
    ReplaceWidget,
    Scene,
    ScrollDirection,
    Size,
    TransitionConfig,
    Vec2,
    WidgetLoader,
    WindowConfig,
    World,
)


def make_world(config=None) -> World:
    cfg = config or Config(
        window=WindowConfig(size=Size(640, 360), resizable=False),
        transition=TransitionConfig(fade_duration=0.0),
    )
    return World(config=cfg, screen=Surface((640, 360)))


def make_panel(assets, spec: PanelSpec) -> tuple[Panel, PanelScene]:
    loader = WidgetLoader(assets["widget_tmx"])
    panel = Panel(loader, spec, is_root=True, animate=False)
    return panel, PanelScene(panel, loader.image_layer("background"))


def test_button_measures_label_once_and_caches_shadow_style(monkeypatch):
    from nextrpg import Button, Canvas, Color, Text, TextConfig

    calls = []
    original_size = Text.size

    def spy_size(self, *args, **kwargs):
        calls.append(self)
        return original_size(self, *args, **kwargs)

    monkeypatch.setattr(Text, "size", spy_size)
    style = TextConfig(size=20)
    button = Button(ButtonSpec("play"), Rect(0, 0, 100, 40), style)
    assert len(calls) == 1
    assert button._label_size == original_size(button._label, default_style=style)
    assert button._shadow_style.color == Color(0, 0, 0, 140)
    # The shadow is its own Text: the label runs already carry ``style``, so
    # reusing the label with default_style would draw a white offset ghost.
    assert button._shadow_label is not button._label
    assert button._shadow_label.runs[0].style == button._shadow_style
    assert button._shadow_label.runs[0].style.font == style.font
    assert button._shadow_label.runs[0].style.size == style.size

    surface = Surface((100, 40), pygame.SRCALPHA)
    button.draw(Canvas(surface))
    button.selected = True
    button.draw(Canvas(surface), alpha=0.5)
    assert len(calls) == 1  # drawing reuses the cached measurement


def test_image_layer_prefers_hi_res_sibling(assets):
    from nextrpg import Drawing, Size

    # The Tiled layer keeps referencing the logical-resolution image, while a
    # "@2x" sibling supplies native pixels for high-DPI render targets.
    big = Surface((1280, 720))
    big.fill((10, 20, 30))
    pygame.image.save(big, assets["dir"] / "bg@2x.png")

    drawing = WidgetLoader(assets["widget_tmx"]).image_layer("background")
    assert isinstance(drawing, Drawing)
    assert drawing.size == Size(640, 360)
    assert drawing.surface.get_size() == (1280, 720)


def test_widget_loader(assets):
    loader = WidgetLoader(assets["widget_tmx"])
    background = loader.image_layer("background")
    assert background.size == Size(640, 360)
    assert loader.rect("row") == Rect(50, 20, 300, 50)
    assert loader.has_rect("missing")
    assert not loader.has_rect("nope")
    assert loader.object("row").name == "row"
    import pytest

    with pytest.raises(KeyError):
        loader.rect("nope")
    with pytest.raises(TypeError):
        loader.image_layer("floor")
    with pytest.raises(KeyError):
        loader.image_layer("nope")


def test_horizontal_panel_layout_and_draw(assets):
    calls = []

    def click(button, state):
        calls.append((button.spec.label, state))

    panel, scene = make_panel(
        assets,
        PanelSpec(
            name="row",
            direction=ScrollDirection.HORIZONTAL,
            loop=True,
            enter_animation=False,
            widgets=(ButtonSpec("alpha", click), ButtonSpec("beta", click)),
        ),
    )
    assert [b.spec.label for b in panel.buttons] == ["alpha", "beta"]
    assert all(b.parent is panel for b in panel.buttons)
    first, second = panel.buttons
    # Two equal cells across the 300px-wide region.
    assert first.rect.center.x == 125
    assert second.rect.center.x == 275
    assert first.rect.y >= 20 and first.rect.bottom <= 70

    world = make_world()
    world.set_scene(scene)
    world.tick(1 / 60)
    # Background image was drawn (its yellow marker is visible).
    assert world.screen is not None
    assert world.screen.get_at((20, 20))[:3] == (200, 180, 60)
    # Scene and world context is reachable from widgets.
    assert first.world is world
    assert first.scene is scene

    # Right selects next, wrapping with loop=True.
    world.dispatch(KeyDown(pygame.K_RIGHT))
    assert panel.selected == 1
    world.dispatch(KeyDown(pygame.K_RIGHT))
    assert panel.selected == 0
    world.dispatch(KeyDown(pygame.K_RIGHT))
    assert panel.selected == 1
    world.dispatch(KeyDown(pygame.K_LEFT))
    assert panel.selected == 0
    # Confirm activates the selected button with (button, state).
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert calls == [("alpha", world.state)]

    # Mouse hover and click.
    world.dispatch(MouseMove(Vec2(second.rect.center.x, second.rect.center.y)))
    assert panel.selected == 1
    world.dispatch(MouseMove(Vec2(5, 5)))
    assert panel.selected == 1
    world.dispatch(MouseDown(Vec2(first.rect.center.x, first.rect.center.y), 1))
    assert panel.selected == 0
    assert calls[-1] == ("alpha", world.state)
    world.dispatch(MouseDown(Vec2(600, 300), 1))
    assert len(calls) == 2


def test_panel_loop_false_and_vertical_scroll(assets):
    widgets = tuple(
        ButtonSpec(f"item {i}", size=Size(200, 40)) for i in range(8)
    )
    panel, scene = make_panel(
        assets,
        PanelSpec(
            name="panel",
            direction=ScrollDirection.VERTICAL,
            loop=False,
            enter_animation=False,
            widgets=widgets,
        ),
    )
    # Region is 120px tall; eight 40px buttons plus gaps need scrolling.
    assert panel._scrollable
    world = make_world()
    world.set_scene(scene)
    # Up at the top does nothing (loop=False).
    world.dispatch(KeyDown(pygame.K_UP))
    assert panel.selected == 0
    for _ in range(12):
        world.dispatch(KeyDown(pygame.K_DOWN))
        world.tick(1 / 60)
    assert panel.selected == 7
    for _ in range(20):
        world.tick(1 / 60)
    assert panel._scroll_target > 0
    assert panel.scroll > 0
    # Drawing with scrolling and clipping runs cleanly.
    world.tick(1 / 60)
    # Selected button after scrolling should be inside the visible region.
    visible_rect = panel._button_rect(panel.buttons[panel.selected])
    assert panel.region.top <= visible_rect.center.y <= panel.region.bottom


def test_child_panel_replace_widget_and_cancel(assets):
    replaced = []

    def on_child_click(button, state):
        replaced.append(button.spec.label)
        return ReplaceWidget(ButtonSpec("updated"), button)

    def open_child(button, state):
        return AddChildWidget(
            PanelSpec(
                name="panel",
                direction=ScrollDirection.VERTICAL,
                loop=False,
                enter_animation=False,
                widgets=(
                    ButtonSpec("old", on_child_click),
                    ButtonSpec("second"),
                ),
            )
        )

    panel, scene = make_panel(
        assets,
        PanelSpec(
            name="row",
            direction=ScrollDirection.HORIZONTAL,
            enter_animation=False,
            widgets=(ButtonSpec("open", open_child),),
        ),
    )
    world = make_world()
    world.set_scene(scene)
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert panel._child is not None
    child = panel._child
    assert [b.spec.label for b in child.buttons] == ["old", "second"]
    assert panel.active_panel is child
    # Input goes to the child while it is open.
    world.dispatch(KeyDown(pygame.K_DOWN))
    assert child.selected == 1
    world.dispatch(KeyDown(pygame.K_UP))
    assert child.selected == 0
    world.dispatch(KeyDown(pygame.K_RETURN))
    child = panel._child
    assert replaced == ["old"]
    assert child.buttons[0].spec.label == "updated"
    # Cancel closes the child, then the parent handles input again.
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    assert panel._child is None
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert panel._child is not None


def test_panel_enter_animation(assets):
    panel, _scene = make_panel(
        assets,
        PanelSpec(name="row", enter_animation=True, widgets=(ButtonSpec("x"),)),
    )
    # A root panel created with animate=False stays static; a child panel with
    # enter_animation animates in and ignores input until ready.
    panel.animate = True
    panel.elapsed = 0.0
    assert not panel.ready
    panel._world = world = make_world()
    assert panel.handle(KeyDown(pygame.K_RETURN), world)
    panel.update(1.0, world)
    assert panel.ready
    assert panel.handle(KeyDown(pygame.K_RETURN), world)


def test_go_to_and_quit_game_actions(assets):
    target = []

    class TargetScene(Scene):
        def draw(self, canvas, world):
            canvas.fill(Color(10, 20, 30))

    def factory(world):
        target.append(world)
        return TargetScene()

    _panel, scene = make_panel(
        assets,
        PanelSpec(
            name="row",
            direction=ScrollDirection.HORIZONTAL,
            enter_animation=False,
            widgets=(
                ButtonSpec("go", lambda b, s: GoTo(factory)),
                ButtonSpec("quit", lambda b, s: QuitGame()),
            ),
        ),
    )
    world = make_world()
    world.set_scene(scene)
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert isinstance(world.current_scene, TargetScene)
    assert target == [world]

    world.set_scene(scene)
    world.dispatch(KeyDown(pygame.K_RIGHT))
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert not world.running


def test_invalid_callback_result_raises(assets):
    _panel, scene = make_panel(
        assets,
        PanelSpec(
            name="row",
            enter_animation=False,
            widgets=(ButtonSpec("bad", lambda b, s: "nope"),),
        ),
    )
    world = make_world()
    world.set_scene(scene)
    import pytest

    with pytest.raises(TypeError):
        world.dispatch(KeyDown(pygame.K_RETURN))


def test_menu_overlay_backdrop_and_close(assets):
    events = []
    parent_scene = PanelScene(
        Panel(
            WidgetLoader(assets["widget_tmx"]),
            PanelSpec(name="row", enter_animation=False, widgets=()),
            is_root=True,
            animate=False,
        )
    )

    def inspect(button, state):
        events.append((button.scene, button.world))

    menu_config = MenuConfig(
        build=lambda: PanelSpec(
            name="row",
            direction=ScrollDirection.HORIZONTAL,
            enter_animation=False,
            widgets=(
                ButtonSpec("save", inspect),
                ButtonSpec(
                    "open",
                    lambda b, s: AddChildWidget(
                        PanelSpec(
                            name="panel",
                            enter_animation=False,
                            loop=False,
                            widgets=(ButtonSpec("child"),),
                        )
                    ),
                ),
            ),
        ),
        tmx=assets["widget_tmx"],
        dim=Color(0, 0, 0, 120),
        blur=True,
        enter_duration=0.0,
    )
    world = make_world()
    world.set_scene(parent_scene)
    overlay = MenuOverlay(parent_scene, menu_config)
    world.push_scene(overlay)
    world.tick(1 / 60)
    assert world.current_scene is overlay
    assert overlay.panel.ready

    # Confirm activates "save", whose callback can see its parent scene.
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert events == [(parent_scene, world)]

    # Open a child panel; the first cancel closes it, the second closes the menu.
    world.dispatch(KeyDown(pygame.K_RIGHT))
    world.dispatch(KeyDown(pygame.K_RETURN))
    assert overlay.panel._child is not None
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    assert overlay.panel._child is None
    assert world.current_scene is overlay
    world.dispatch(KeyDown(pygame.K_ESCAPE))
    assert world.current_scene is parent_scene


def test_menu_overlay_backdrop_renders_at_native_scale(assets):
    seen_scales = []

    class Parent(Scene):
        def draw(self, canvas, world):
            seen_scales.append(canvas.scale)

    parent_scene = Parent()
    cfg = Config(
        window=WindowConfig(size=Size(640, 360), resizable=False),
        transition=TransitionConfig(fade_duration=0.0),
    )
    world = World(
        config=cfg,
        screen=Surface((1280, 720)),
        render_scale=2.0,
    )
    menu_config = MenuConfig(
        build=lambda: PanelSpec(
            name="row",
            enter_animation=False,
            widgets=(ButtonSpec("ok"),),
        ),
        tmx=assets["widget_tmx"],
        blur=True,
        enter_duration=0.0,
    )
    world.set_scene(parent_scene)
    overlay = MenuOverlay(parent_scene, menu_config)
    world.push_scene(overlay)
    world.render()

    # The snapshot is rendered directly on the native-resolution target: the
    # parent scene draws through a scaled Canvas and no upscaling happens later.
    assert seen_scales == [2.0]
    assert overlay._backdrop is not None
    assert overlay._backdrop.get_size() == (1280, 720)

    # Back to a native window: the snapshot is rebuilt at the new pixel size.
    world.screen = Surface((640, 360))
    world.render_scale = 1.0
    world.render()
    assert seen_scales == [2.0, 1.0]
    assert overlay._backdrop.get_size() == (640, 360)
