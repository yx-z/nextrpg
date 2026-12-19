from types import SimpleNamespace

import pygame
import pytest
from pygame import SRCALPHA, Surface

from nextrpg import (
    AvatarPosition,
    Config,
    Effect,
    KeyDown,
    Letterbox,
    Rect,
    Say,
    StoryCompileError,
    StoryRunner,
    Text,
    Vec2,
    Wait,
    cutscene,
    fade_out_character,
    say,
    story,
    transform_story,
    wait,
)
from nextrpg.drawing import Canvas

# Message texts referenced from story annotations (looked up at compile time).
one = "one"
hello = "hello"
inner = "inner"
before = "before"
after = "after"
line = "line"
during = "during"
short = "short"
ok = "ok"
x = "x"


class Recorded(Effect):
    def __init__(self, kind: str, payload=None) -> None:
        self.kind = kind
        self.payload = payload
        self.result = None

    def update(self, dt, scene) -> bool:
        return True


class Recorder:
    def __init__(self) -> None:
        self.calls = []

    def say(self, message, *options):
        self.calls.append((message, options))
        return Recorded("say", (message, options))


@story
def two_lines(target):
    target: one
    target["Speaker"]: f"two {1 + 1}"  # noqa: B032 - DSL dialogue annotation


@story
def options_line(target):
    target[AvatarPosition.RIGHT, "Reid"]: hello  # noqa: B032 - DSL annotation


@story
def nested_inner(target):
    target: inner


@story
def nested_outer(target):
    target: before
    nested_inner(target)
    target: after


@story
def command_story(target, character):
    wait(0.5)
    fade_out_character(character)


_recorder_holder = []


@story
def plain_say_call():
    say(_recorder_holder[0], "explicit")


@story
def returns_value(target):
    target: line
    return 123


@cutscene
def cutscene_story(target):
    target: during
    return 7


@story
def short_story(target):
    target: short


def make_nested(prefix: str):
    @story
    def closure(target):
        target: f"{prefix}!"

    return closure


def _run(runner: StoryRunner, scene, dt: float = 0.0, steps: int = 10) -> None:
    while not runner.finished and steps > 0:
        runner.update(dt, scene)
        steps -= 1


def test_story_dialogue_forms():
    rec = Recorder()
    runner = StoryRunner(transform_story(two_lines), (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert runner.finished
    assert rec.calls == [("one", ()), ("two 2", ("Speaker",))]


def test_story_bracket_options():
    rec = Recorder()
    runner = StoryRunner(transform_story(options_line), (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert rec.calls == [("hello", (AvatarPosition.RIGHT, "Reid"))]


def test_story_nested_call_is_yield_from():
    rec = Recorder()
    runner = StoryRunner(transform_story(nested_outer), (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert [c[0] for c in rec.calls] == ["before", "inner", "after"]


def test_story_closure_and_dedent():
    rec = Recorder()
    compiled = transform_story(make_nested("wow"))
    runner = StoryRunner(compiled, (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert rec.calls == [("wow!", ())]


def test_story_commands_are_yielded():
    character = SimpleNamespace(alpha=1.0, visible=True)
    runner = StoryRunner(transform_story(command_story), (None, character))
    runner.start(None)
    assert isinstance(runner.effect, Wait)
    assert not runner.effect.update(0.1, None)
    assert runner.effect.update(0.5, None)
    runner.update(0.0, None)
    # Wait completed -> FadeOutCharacter is current.
    assert type(runner.effect).__name__ == "FadeOutCharacter"
    for _ in range(20):
        runner.update(0.1, None)
    assert runner.finished
    assert character.visible is False
    assert character.alpha == 0.0


def test_explicit_say_helper_story():
    rec = Recorder()
    _recorder_holder.append(rec)
    try:
        runner = StoryRunner(transform_story(plain_say_call), ())
        runner.start(None)
        _run(runner, None, 1.0)
    finally:
        _recorder_holder.clear()
    assert rec.calls == [("explicit", ())]


def test_story_return_value_propagates():
    rec = Recorder()
    runner = StoryRunner(transform_story(returns_value), (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert runner.finished
    assert runner.result == 123
    assert rec.calls == [("line", ())]


def test_story_identity_and_event_spec_compiles_once():
    compiled = transform_story(two_lines)
    assert transform_story(two_lines) is compiled
    ev = __import__("nextrpg").EventSpec(two_lines)
    assert ev.compiled is compiled
    assert ev.with_story(nested_inner).compiled is transform_story(nested_inner)


def test_lambda_and_source_less_story_rejected():
    with pytest.raises(StoryCompileError):
        story(lambda target: None)
    exec_ns: dict = {}
    exec("def dynamic(target):\n    target: 'x'\n", exec_ns)  # noqa: S102
    with pytest.raises(StoryCompileError):
        transform_story(exec_ns["dynamic"])


def test_non_standalone_command_rejected():
    with pytest.raises(StoryCompileError):

        @story
        def bad(target):
            captured = wait(0.5)
            return captured

    with pytest.raises(StoryCompileError):

        @story
        def bad_story(target):
            result = nested_inner(target)  # noqa: F841 - rejected at compile time


def test_local_function_named_like_command_not_lowered():
    rec = Recorder()
    calls = []

    @story
    def story_with_local(target):
        def wait(seconds):
            calls.append(seconds)

        wait(3)
        target: ok

    runner = StoryRunner(story_with_local, (rec,))
    runner.start(None)
    _run(runner, None, 1.0)
    assert calls == [3]
    assert rec.calls == [("ok", ())]


def test_yielding_non_effect_raises():
    @story
    def bad_yield(target):
        yield "not an effect"
        target: x

    runner = StoryRunner(bad_yield, (Recorder(),))
    with pytest.raises(TypeError):
        runner.start(None)


def test_cutscene_letterbox_persists_and_clears():
    class FakeScene:
        def __init__(self):
            self.world = SimpleNamespace(config=Config())
            self._letterbox = None

    rec = Recorder()
    scene = FakeScene()
    runner = StoryRunner(cutscene_story, (rec,))
    runner.start(scene)
    assert isinstance(runner.effect, Letterbox)
    assert runner.effect.show is True
    assert scene._letterbox is runner.effect
    runner.update(1.0, scene)
    # Letterbox done -> dialogue effect; bars stay registered on the scene.
    assert isinstance(runner.effect, Recorded)
    assert scene._letterbox is not None
    runner.update(1.0, scene)
    # After dialogue -> hide bars.
    assert isinstance(runner.effect, Letterbox)
    assert runner.effect.show is False
    runner.update(1.0, scene)
    assert runner.finished
    assert runner.result == 7
    assert scene._letterbox is None


def test_say_effect_lifecycle_and_draw():
    scene = SimpleNamespace(world=SimpleNamespace(config=Config()))
    effect = Say(None, "Hello world", ("Speaker",))
    effect.start(scene)
    assert effect._name == "Speaker"
    assert effect._total_chars == len("Hello world")

    surface = Surface((800, 400), SRCALPHA)
    canvas = Canvas(surface)
    effect.draw(canvas, scene)
    assert not effect._fully_revealed
    # First confirm reveals everything, second confirm dismisses the bubble.
    assert effect.handle(KeyDown(pygame.K_RETURN), scene)
    assert effect._state == "in"
    assert effect._fully_revealed
    effect.update(0.2, scene)
    effect.draw(canvas, scene)
    drawn = sum(
        1 for x in range(800) for y in range(400)
        if surface.get_at((x, y))[3] > 0
    )
    assert drawn > 0
    assert effect.handle(KeyDown(pygame.K_RETURN), scene)
    assert effect._state == "out"
    assert effect.update(1.0, scene) is True

    # Invalid option is reported with a helpful error.
    bad = Say(None, "x", (object(),))
    with pytest.raises(TypeError):
        bad.start(scene)


def test_say_draw_reuses_cached_bubble_layer_until_geometry_changes():
    scene = SimpleNamespace(world=SimpleNamespace(config=Config()))
    effect = Say(None, "Hello world", ("Speaker",))
    effect.start(scene)
    surface = Surface((800, 400), SRCALPHA)
    canvas = Canvas(surface)
    # Fade in a little so the bubble is actually drawn.
    effect.update(0.05, scene)
    effect.draw(canvas, scene)
    first_layer = effect._bubble_layer
    assert first_layer is not None
    first_origin = effect._bubble_origin
    # The per-frame alpha fade must not leak onto the cached layer.
    assert first_layer.get_alpha() in (None, 255)

    effect.update(0.05, scene)
    surface.fill((0, 0, 0, 0))
    effect.draw(canvas, scene)
    assert effect._bubble_layer is first_layer
    assert effect._bubble_origin == first_origin
    assert first_layer.get_alpha() in (None, 255)

    # A different screen size moves the bubble, rebuilding the layer.
    effect.draw(Canvas(Surface((640, 360), SRCALPHA)), scene)
    assert effect._bubble_layer is not None
    assert effect._bubble_layer is not first_layer


def test_say_accepts_text_and_drawings():
    scene = SimpleNamespace(world=SimpleNamespace(config=Config()))
    drawing = __import__("nextrpg").Drawing(Surface((16, 16), SRCALPHA))
    rich = Text("hi ") + drawing
    effect = Say(None, rich)
    effect.start(scene)
    assert effect._total_chars == 4
    effect2 = Say(None, drawing)
    effect2.start(scene)
    assert effect2._total_chars == 1


def test_say_tail_is_a_slanted_triangle_pointing_towards_the_speaker():
    cfg = Config().say
    bubble = Rect(100, 100, 300, 120)
    left = Say._tail_points(cfg, bubble, Vec2(150, 400), above=True)
    right = Say._tail_points(cfg, bubble, Vec2(450, 400), above=True)

    for points in (left, right):
        # Base lies on the bubble's bottom edge, tip points down at the speaker.
        assert points[0].y == bubble.bottom
        assert points[1].y == bubble.bottom
        assert points[2].y == bubble.bottom + cfg.tail_height
        xs = [p.x for p in points]
        # Scalene (tilted), not a symmetric isosceles tick: the tip sits w1
        # from the near base corner and w2 from the far one.
        assert max(xs) - min(xs) == pytest.approx(cfg.tail_width2)
        assert len({round(x, 3) for x in xs}) == 3
        apex_x = points[2].x
        offsets = sorted(abs(apex_x - p.x) for p in points[:2])
        assert offsets == pytest.approx([cfg.tail_width1, cfg.tail_width2])

    # Speaker on the left: tail leans right of the bubble centre and the tip
    # points back towards the speaker; speaker on the right mirrors it.
    centre = bubble.center.x
    assert left[2].x == pytest.approx(centre + cfg.tail_offset)
    assert right[2].x == pytest.approx(centre - cfg.tail_offset)
    left_xs = sorted(p.x for p in left)
    right_xs = sorted((p.x for p in right), reverse=True)
    for lx, rx in zip(left_xs, right_xs):
        assert lx + rx == pytest.approx(2 * centre)

    # A narrow bubble keeps the clamped tail within the bubble's footprint.
    narrow = Rect(100, 100, 40, 120)
    clamped = Say._tail_points(cfg, narrow, Vec2(10, 400), above=True)
    assert all(narrow.left <= p.x <= narrow.right for p in clamped)

    # A normal bubble keeps the tail inside its rounded edge section.
    normal = Say._tail_points(cfg, bubble, Vec2(10, 400), above=True)
    inset = cfg.border_radius + 2
    assert min(p.x for p in normal) >= bubble.left + inset
    assert max(p.x for p in normal) <= bubble.right - inset


def test_wait_effect():
    wait_effect = Wait(0.5)
    wait_effect.start(None)
    assert not wait_effect.update(0.2, None)
    assert wait_effect.update(0.3, None)
