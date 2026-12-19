import pytest

from nextrpg import (
    BLACK,
    WHITE,
    Color,
    Config,
    SayConfig,
    TextConfig,
    WindowConfig,
)
from nextrpg.geometry import Size


def test_color_basics_and_validation():
    c = Color(10, 20, 30)
    assert c.rgb == (10, 20, 30)
    assert c.rgba == (10, 20, 30, 255)
    assert tuple(c) == (10, 20, 30, 255)
    assert c.with_alpha(128) == Color(10, 20, 30, 128)
    assert c.scale_alpha(0.5) == Color(10, 20, 30, 128)
    with pytest.raises(ValueError):
        c.with_alpha(999)
    assert c.scale_alpha(2) == Color(10, 20, 30, 255)
    with pytest.raises(ValueError):
        Color(300, 0, 0)


def test_color_hex_and_mix():
    assert Color.from_hex("#ff8000", 255) == Color(255, 128, 0)
    assert Color.from_hex("00ff00", alpha=10) == Color(0, 255, 0, 10)
    with pytest.raises(ValueError):
        Color.from_hex("nope", 255)
    assert BLACK.mix(WHITE, 0.5) == Color(128, 128, 128)
    assert BLACK.mix(WHITE, 0) == BLACK
    assert BLACK.mix(WHITE, 1) == WHITE


def test_config_defaults_are_independent_instances():
    first = Config()
    other = Config(window=WindowConfig(title="other", size=Size(320, 240)))
    assert first.window.title == "nextrpg"
    assert first.window.size == Size(1280, 720)
    assert other.window.title == "other"
    assert other.window.size == Size(320, 240)
    assert first != other


def test_text_config_immutable_helpers():
    base = TextConfig()
    changed = base.with_font("Courier").with_size(12).with_color(WHITE).with_wrap(100).with_line_spacing(2)
    assert base.font == "Arial" and base.size == 28 and base.wrap is None
    assert changed.font == "Courier"
    assert changed.size == 12
    assert changed.wrap == 100
    assert changed.line_spacing == 2


def test_say_styles_resolve_from_the_owning_config():
    cfg = Config(text=TextConfig(font="Courier", size=14, color=WHITE))
    assert cfg.say_text_style.font == "Courier"
    assert cfg.say_text_style.color == BLACK
    assert cfg.say_name_style.color.a == 255
    custom = Config(
        text=cfg.text,
        say=SayConfig(text=TextConfig(size=30), name_text=TextConfig(size=10)),
    )
    assert custom.say_text_style.size == 30
    assert custom.say_name_style.size == 10
    # A different config is unaffected (no ambient state).
    assert cfg.say_text_style.size == 14
