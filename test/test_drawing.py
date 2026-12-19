from itertools import pairwise

import pygame
import pytest
from pygame import SRCALPHA, Surface

from nextrpg import (
    Anchor,
    Color,
    Config,
    Direction,
    Drawing,
    Padding,
    Rect,
    RpgMakerCharacterDrawing,
    Size,
    StaticCharacterDrawing,
    Text,
    TextConfig,
    Vec2,
    blur_surface,
    decode,
    encode,
)
from nextrpg.drawing import Canvas


def _image(tmp_path, name="img.png", size=(32, 16), color=(200, 10, 10, 255)):
    surface = Surface(size, SRCALPHA)
    surface.fill(color)
    surface.fill((0, 0, 0, 255), pygame.Rect(0, 0, 4, 4))
    path = tmp_path / name
    pygame.image.save(surface, path)
    return path


def test_drawing_from_file_crop_and_save(tmp_path):
    path = _image(tmp_path)
    drawing = Drawing(path)
    assert drawing.size == Size(32, 16)
    assert drawing.width == 32 and drawing.height == 16

    cropped = drawing.crop(Rect(4, 0, 8, 8))
    assert cropped.size == Size(8, 8)
    # Cropped drawing remembers its source and crop for saving.
    encoded = encode(cropped)
    restored = decode(encoded)
    assert isinstance(restored, Drawing)
    assert restored.size == Size(8, 8)
    assert restored.to_save()["crop"] == [4.0, 0.0, 8.0, 8.0]

    with pytest.raises(ValueError):
        drawing.crop(Rect(100, 100, 10, 10))


def test_drawing_scale_flip_alpha_are_new_objects(tmp_path):
    path = _image(tmp_path)
    drawing = Drawing(path)
    scaled = drawing.scale(Size(64, 32))
    assert scaled.size == Size(64, 32)
    flipped = drawing.flip(horizontal=True)
    assert flipped.surface.get_at((0, 0)) == drawing.surface.get_at((31, 0))
    faded = drawing.with_alpha(0.5)
    target = Surface((32, 16), SRCALPHA)
    faded.blit(Canvas(target), Vec2(0, 0))
    assert target.get_at((10, 10))[3] == 128
    assert faded is not drawing


def test_drawing_from_surface_cannot_be_saved():
    drawing = Drawing(Surface((4, 4)))
    with pytest.raises(ValueError):
        drawing.to_save()


def test_drawing_blit_anchor_and_canvas(tmp_path):
    path = _image(tmp_path, size=(16, 16), color=(10, 200, 10, 255))
    drawing = Drawing(path)
    surface = Surface((64, 64), SRCALPHA)
    canvas = Canvas(surface)
    drawing.blit(canvas, Vec2(32, 32))
    assert surface.get_at((42, 42))[:3] == (10, 200, 10)
    surface.fill((0, 0, 0, 0))
    drawing.blit(canvas, Vec2(32, 32), anchor=Anchor.BOTTOM)
    assert surface.get_at((34, 26))[:3] == (10, 200, 10)
    assert surface.get_at((42, 10))[3] == 0


def test_canvas_primitives(tmp_path):
    surface = Surface((80, 60), SRCALPHA)
    canvas = Canvas(surface)
    canvas.fill(Color(0, 0, 0, 255))
    assert canvas.size == Size(80, 60)
    canvas.rect(Rect(0, 0, 20, 20), Color(255, 0, 0))
    assert surface.get_at((5, 5))[:3] == (255, 0, 0)
    canvas.rect(Rect(30, 0, 20, 20), Color(255, 255, 255, 100))
    assert surface.get_at((35, 5))[:3] == (100, 100, 100)
    canvas.rect(Rect(0, 30, 20, 20), Color(0, 0, 0), border_color=Color(0, 0, 255), border_width=2)
    assert surface.get_at((0, 30))[:3] == (0, 0, 255)
    assert surface.get_at((10, 40))[:3] == (0, 0, 0)
    canvas.polygon([Vec2(50, 30), Vec2(70, 30), Vec2(60, 50)], Color(0, 255, 0))
    assert surface.get_at((60, 36))[:3] == (0, 255, 0)
    canvas.polygon([Vec2(50, 0), Vec2(70, 0), Vec2(60, 15)], Color(0, 255, 0, 128))
    assert surface.get_at((60, 4))[1] > 100
    canvas.line(Vec2(0, 55), Vec2(30, 55), Color(255, 255, 0), 2)
    assert surface.get_at((10, 55))[:3] == (255, 255, 0)
    canvas.circle(Vec2(70, 50), 5, Color(255, 0, 255))
    assert surface.get_at((70, 50))[:3] == (255, 0, 255)
    # clipping restores the previous clip
    with canvas.clip(Rect(0, 0, 10, 10)):
        canvas.rect(Rect(0, 0, 80, 60), Color(1, 2, 3))
    assert surface.get_at((5, 5))[:3] == (1, 2, 3)
    assert surface.get_at((15, 15))[:3] != (1, 2, 3)


def test_blur_surface_keeps_size(screen):
    surface = Surface((100, 50))
    surface.fill((255, 0, 0))
    blurred = blur_surface(surface, 10)
    assert blurred.get_size() == (100, 50)


def test_blur_surface_is_gaussian_like_and_invariant_to_input():
    surface = Surface((240, 120)).convert()
    surface.fill((0, 0, 0))
    surface.fill((255, 255, 255), pygame.Rect(80, 20, 80, 80))
    blurred = blur_surface(surface, 8)
    assert blurred is not surface
    assert surface.get_at((80, 20))[:3] == (255, 255, 255)
    assert blurred.get_size() == (240, 120)
    # A hard black/white edge becomes a smooth monotonic ramp: no step bigger
    # than ~5% of full scale per pixel (the old down/up scale gave one big step).
    ramp = [blurred.get_at((x, 60)).r for x in range(64, 100)]
    assert ramp[0] < 20 and ramp[-1] > 235
    assert all(b >= a for a, b in pairwise(ramp))
    assert max(b - a for a, b in pairwise(ramp)) <= 20
    # On pygame-ce the result tracks a true Gaussian closely.
    if hasattr(pygame.transform, "gaussian_blur"):
        reference = pygame.transform.gaussian_blur(surface, 8)
        total = 0
        count = 0
        for y in range(0, 120, 4):
            for x in range(0, 240, 4):
                for channel in range(3):
                    total += abs(blurred.get_at((x, y))[channel] - reference.get_at((x, y))[channel])
                    count += 1
        assert total / count < 4.0


def test_blur_surface_handles_large_frames_and_zero_radius():
    surface = Surface((1280, 800)).convert()
    surface.fill((0, 0, 0))
    surface.fill((255, 255, 255), pygame.Rect(500, 300, 280, 200))
    blurred = blur_surface(surface, 12)
    assert blurred.get_size() == (1280, 800)
    # Half-resolution path still blurs the shape's edge smoothly.
    edge = [blurred.get_at((x, 400)).r for x in range(480, 520)]
    assert edge[0] < 30 and edge[-1] > 225
    assert max(b - a for a, b in pairwise(edge)) <= 20
    assert blur_surface(surface, 0) is surface


def test_text_plain_layout_and_cjk():
    cfg = Config(text=TextConfig(font="Arial", size=20, line_spacing=4))
    text = Text("hello world")
    assert text.plain_text == "hello world"
    layout = text.layout(40, cfg.text)
    assert layout.size.width > 0
    assert layout.size.height >= 2 * 20  # wrapped onto multiple lines
    assert layout.total_chars == len("hello world")

    cjk = Text("中文测试")
    cjk_layout = cjk.layout(None, cfg.text)
    assert cjk_layout.total_chars == 4
    assert cjk_layout.size.width > 0
    assert cjk_layout.size.height > 0


def test_text_rich_runs_and_inline_drawing():
    cfg = TextConfig(size=20)
    style = cfg.with_color(Color(255, 0, 0))
    drawing = Drawing(Surface((16, 16), SRCALPHA))
    rich = Text("a", style) + drawing + Text("b", cfg)
    assert rich.plain_text == "ab"
    assert len(rich.runs) == 3
    layout = rich.layout(None, cfg)
    assert layout.total_chars == 3  # 'a', drawing counts as one, 'b'
    assert layout.size.height >= 16
    restyled = rich.with_style(cfg.with_color(Color(0, 255, 0)))
    assert all(run.style.color == Color(0, 255, 0) for run in restyled.runs)


def test_text_draw_reveal_and_alpha():
    cfg = TextConfig(size=24)
    surface = Surface((300, 80), SRCALPHA)
    canvas = Canvas(surface)
    text = Text("Hello world", cfg)
    text.draw(canvas, Vec2(4, 4), default_style=cfg, reveal=3)
    partial = sum(
        1 for x in range(300) for y in range(80) if surface.get_at((x, y))[3] > 0
    )
    assert partial > 0
    surface.fill((0, 0, 0, 0))
    text.draw(canvas, Vec2(4, 4), default_style=cfg, reveal=3)
    partial_again = sum(
        1 for x in range(300) for y in range(80) if surface.get_at((x, y))[3] > 0
    )
    assert partial_again == partial
    surface.fill((0, 0, 0, 0))
    text.draw(canvas, Vec2(4, 4), default_style=cfg)
    full = sum(
        1 for x in range(300) for y in range(80) if surface.get_at((x, y))[3] > 0
    )
    assert full > partial
    assert text.size(None, cfg).width > 0


def _rpg_sheet(tmp_path):
    sheet = Surface((144, 384), SRCALPHA)
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    for row in range(4):
        sheet.fill((*colors[row], 255), pygame.Rect(0, row * 96, 144, 96))
    path = tmp_path / "sheet.png"
    pygame.image.save(sheet, path)
    return path


def test_rpg_maker_character_drawing_frames_and_rows(tmp_path):
    path = _rpg_sheet(tmp_path)
    trim = Padding(top=20, right=10, bottom=0, left=10)
    drawing = RpgMakerCharacterDrawing(path, trim=trim)
    # 48x96 cells minus trim -> 28x76 frames.
    assert drawing.size == Size(28, 76)
    frames = drawing.frames(Direction.DOWN)
    assert len(frames) == 4
    assert all(f.size == Size(28, 76) for f in frames)
    # Row colors encode the facing direction: DOWN row0 red, LEFT row1 green etc.
    assert drawing.frame(Direction.DOWN, 0).surface.get_at((5, 5))[:3] == (255, 0, 0)
    assert drawing.frame(Direction.LEFT, 0).surface.get_at((5, 5))[:3] == (0, 255, 0)
    assert drawing.frame(Direction.RIGHT, 0).surface.get_at((5, 5))[:3] == (0, 0, 255)
    assert drawing.frame(Direction.UP, 0).surface.get_at((5, 5))[:3] == (255, 255, 0)
    # Walk frame 0 is the idle middle column, matching frame 2.
    restored = decode(encode(drawing))
    assert isinstance(restored, RpgMakerCharacterDrawing)
    assert restored.size == Size(28, 76)
    assert restored.frame_duration == drawing.frame_duration


def test_canvas_blit_alpha_restores_source_and_supports_area():
    source = Surface((8, 8), SRCALPHA)
    source.fill((200, 100, 50, 255))
    source.set_alpha(128)
    target = Surface((16, 16), SRCALPHA)
    canvas = Canvas(target)
    canvas.blit(source, Vec2(0, 0), alpha=0.25)
    # The per-surface alpha is restored after the translucent blit.
    assert source.get_alpha() == 128
    # ``alpha`` composes multiplicatively with the source's own alpha:
    # 128/255 * 0.25 ≈ 0.125 coverage instead of overriding it to 0.25.
    assert 26 <= target.get_at((2, 2))[3] <= 38
    assert target.get_at((2, 2))[:3] == (200, 100, 50)

    # A later opaque blit still uses the source's own alpha (128), proving the
    # 0.25 fade did not leak onto the shared surface.
    own_alpha = Surface((16, 16), SRCALPHA)
    Canvas(own_alpha).blit(source, Vec2(0, 0))
    assert 120 <= own_alpha.get_at((2, 2))[3] <= 136
    assert source.get_alpha() == 128

    # Zero alpha draws nothing and still leaves the source untouched.
    target.fill((0, 0, 0, 0))
    canvas.blit(source, Vec2(0, 0), alpha=0.0)
    assert target.get_at((2, 2))[3] == 0
    assert source.get_alpha() == 128

    # ``area`` selects a source sub-rectangle placed at ``position``.
    big = Surface((8, 8), SRCALPHA)
    big.fill((10, 20, 30, 255))
    big.fill((250, 240, 230, 255), pygame.Rect(4, 4, 4, 4))
    opaque_target = Surface((16, 16), SRCALPHA)
    Canvas(opaque_target).blit(big, Vec2(2, 2), area=Rect(4, 4, 4, 4))
    assert opaque_target.get_at((2, 2))[:3] == (250, 240, 230)
    assert opaque_target.get_at((5, 5))[:3] == (250, 240, 230)
    assert opaque_target.get_at((1, 1))[3] == 0
    assert opaque_target.get_at((6, 6))[3] == 0

    # Translucent + area blit fades the copied region and restores alpha.
    big.set_alpha(255)
    faded_target = Surface((16, 16), SRCALPHA)
    Canvas(faded_target).blit(
        big, Vec2(2, 2), area=Rect(4, 4, 4, 4), alpha=0.5
    )
    assert big.get_alpha() == 255
    assert 120 <= faded_target.get_at((3, 3))[3] <= 136
    assert faded_target.get_at((1, 1))[3] == 0


def test_canvas_scale_maps_logical_coordinates_and_rasters_text_natively():
    from nextrpg import clear_caches
    from nextrpg.drawing import _render_text, _scaled_cache, clear_scaled_cache

    clear_caches()
    surface = Surface((64, 36))
    canvas = Canvas(surface, scale=2.0, logical_size=Size(32, 18))
    assert canvas.size == Size(32, 18)
    assert canvas.area == Rect(0, 0, 32, 18)

    canvas.fill(Color(0, 0, 0))
    canvas.rect(Rect(4, 4, 8, 6), Color(255, 0, 0), radius=1)
    # Logical (4,4)-(12,10) becomes physical (8,8)-(24,20).
    assert surface.get_at((9, 9))[:3] == (255, 0, 0)
    assert surface.get_at((22, 18))[:3] == (255, 0, 0)
    assert surface.get_at((25, 9))[:3] == (0, 0, 0)

    # Blitted images are scaled in logical coordinates and cached per scale.
    image = Surface((4, 4))
    image.fill((0, 255, 0))
    canvas.blit(image, Vec2(16, 2))
    assert surface.get_at((32, 4))[:3] == (0, 255, 0)
    assert surface.get_at((39, 11))[:3] == (0, 255, 0)
    assert surface.get_at((40, 12))[:3] == (0, 0, 0)
    assert image in _scaled_cache

    # Clipping rects are mapped into physical pixels too.
    with canvas.clip(Rect(0, 0, 4, 4)):
        assert surface.get_clip() == pygame.Rect(0, 0, 8, 8)
    assert surface.get_clip() == pygame.Rect(0, 0, 64, 36)

    # Glyphs are rasterized at style.size * scale instead of upsampled.
    style = TextConfig(font="Arial", size=12, color=Color(255, 255, 255))
    small = _render_text("Menu", style)
    large = _render_text("Menu", style, 2.0)
    assert abs(large.get_height() - 2 * small.get_height()) <= 2
    assert abs(large.get_width() - 2 * small.get_width()) <= 3

    clear_scaled_cache()
    assert len(_scaled_cache) == 0


def test_hi_res_drawing_uses_logical_size_and_draws_at_display_size():
    from nextrpg import clear_caches

    clear_caches()
    # A 16x16 pixel artwork representing a 8x8 logical box (a "@2x" asset).
    source = Surface((16, 16))
    source.fill((200, 0, 0))
    drawing = Drawing(source, logical_size=Size(8, 8))
    assert drawing.size == Size(8, 8)
    assert drawing.width == 8 and drawing.height == 8

    # Native canvas: the hi-res art is downsampled into its 8x8 logical box.
    surface = Surface((32, 32))
    surface.fill((0, 0, 0))
    drawing.blit(Canvas(surface), Vec2(4, 4))
    assert surface.get_at((4, 4))[:3] == (200, 0, 0)
    assert surface.get_at((11, 11))[:3] == (200, 0, 0)
    assert surface.get_at((12, 12))[:3] == (0, 0, 0)

    # Scaled canvas (2x): the 8x8 logical box becomes 16x16 physical pixels,
    # so the 16x16 source is blitted 1:1 without any resampling.
    scaled = Surface((64, 64))
    scaled.fill((0, 0, 0))
    canvas = Canvas(scaled, scale=2.0, logical_size=Size(32, 32))
    drawing.blit(canvas, Vec2(4, 4))
    assert scaled.get_at((8, 8))[:3] == (200, 0, 0)
    assert scaled.get_at((23, 23))[:3] == (200, 0, 0)
    assert scaled.get_at((24, 24))[:3] == (0, 0, 0)


def test_hi_res_drawing_crop_and_save_roundtrip(tmp_path):
    from nextrpg import clear_caches

    clear_caches()
    big = Surface((16, 16))
    big.fill((10, 20, 30))
    big.fill((90, 180, 220), pygame.Rect(8, 0, 8, 16))
    path = tmp_path / "art@2x.png"
    pygame.image.save(big, path)

    drawing = Drawing(path, logical_size=Size(8, 8))
    assert drawing.surface.get_size() == (16, 16)
    assert drawing.size == Size(8, 8)

    # Crops use logical coordinates and keep the source scale.
    right = drawing.crop(Rect(4, 0, 4, 8))
    assert right.size == Size(4, 8)
    assert right.surface.get_size() == (8, 16)
    assert right.surface.get_at((2, 2))[:3] == (90, 180, 220)

    # logical_size survives the save roundtrip only when it differs from pixels.
    restored = Drawing.from_save(drawing.to_save())
    assert restored.size == Size(8, 8)
    assert restored.surface.get_size() == (16, 16)
    plain_path = tmp_path / "plain.png"
    pygame.image.save(big, plain_path)
    assert "logical_size" not in Drawing(plain_path).to_save()


def test_alpha_blit_multiplies_existing_surface_alpha():
    from nextrpg import Canvas, Vec2

    target = Surface((4, 4))
    target.fill((0, 0, 0))
    source = Surface((4, 4))
    source.fill((255, 255, 255))
    source.set_alpha(200)
    # Final coverage should be 200/255 * 0.5 ≈ 0.39, not 0.5 overwriting 200.
    Canvas(target).blit(source, Vec2(0, 2), alpha=0.5)
    assert 92 <= target.get_at((0, 2))[0] <= 108
    assert source.get_alpha() == 200  # restored after the blit

    # Without a prior per-surface alpha the plain alpha still applies.
    plain = Surface((4, 4))
    plain.fill((255, 255, 255))
    target.fill((0, 0, 0))
    Canvas(target).blit(plain, Vec2(0, 2), alpha=0.5)
    assert 120 <= target.get_at((0, 2))[0] <= 136


def test_get_font_resolves_real_bold_face_like_sysfont():
    from nextrpg.drawing import get_font

    family = "Microsoft JhengHei"
    for bold in (False, True):
        ours = get_font(family, 20, bold, False)
        reference = pygame.font.SysFont(family, 20, bold, False)
        assert pygame.image.tobytes(
            ours.render("start", True, (255, 255, 255)), "RGBA"
        ) == pygame.image.tobytes(
            reference.render("start", True, (255, 255, 255)), "RGBA"
        )


def test_text_equality_hash_and_shared_layout_cache():
    cfg = TextConfig(size=20)
    a = Text("hello", cfg)
    b = Text("hello", cfg)
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1
    # Equal texts hit the same layout cache entry.
    assert a.layout(None, cfg) is b.layout(None, cfg)
    # Different style or content means different runs.
    other_color = Text("hello", cfg.with_color(Color(255, 0, 0)))
    assert a != other_color
    assert a != Text("hello!")
    assert a != "hello"


def test_translucent_rect_uses_cached_shape_layer_and_clear_caches():
    from nextrpg import clear_caches
    from nextrpg.drawing import _shape_layer

    clear_caches()
    surface = Surface((64, 64), SRCALPHA)
    canvas = Canvas(surface)
    rect = Rect(4, 4, 20, 20)
    color = Color(10, 20, 30, 128)
    canvas.rect(rect, color, radius=4)
    assert _shape_layer.cache_info().currsize == 1
    first_pixel = surface.get_at((10, 10))
    surface.fill((0, 0, 0, 0))
    canvas.rect(rect, color, radius=4)
    info = _shape_layer.cache_info()
    assert info.currsize == 1
    assert info.hits >= 1
    assert surface.get_at((10, 10)) == first_pixel

    # Layers larger than the cache area cap are rendered directly.
    big = Surface((500, 500), SRCALPHA)
    Canvas(big).rect(Rect(0, 0, 500, 500), Color(0, 0, 0, 128))
    assert _shape_layer.cache_info().currsize == 1

    clear_caches()
    assert _shape_layer.cache_info().currsize == 0


def test_static_character_drawing_roundtrip(tmp_path):
    path = _image(tmp_path)
    drawing = StaticCharacterDrawing(path)
    assert drawing.frames(Direction.UP)[0].size == Size(32, 16)
    restored = decode(encode(drawing))
    assert isinstance(restored, StaticCharacterDrawing)
    assert restored.frames(Direction.LEFT)[0].size == Size(32, 16)
