import nextrpg


def test_clear_caches_drops_cached_resources():
    from nextrpg import Color, Rect, Text, TextConfig, drawing, tmx
    from nextrpg import map as map_module
    from nextrpg.gpu import Surface

    drawing._pil_font("Arial", 20, False, False)
    drawing._render_text("cache-me", TextConfig())
    Text("cache-me", TextConfig()).layout(None, TextConfig())
    canvas = drawing.Canvas(Surface((40, 40)), scale=1.0, logical_size=None)
    canvas.rect(Rect(0, 0, 10, 10), Color(0, 0, 0, 100))
    assert drawing._pil_font.cache_info().currsize > 0
    assert drawing._render_text.cache_info().currsize > 0
    assert drawing._layout.cache_info().currsize > 0

    nextrpg.clear_caches()
    assert drawing._load_surface.cache_info().currsize == 0
    assert drawing._render_text.cache_info().currsize == 0
    assert drawing._layout.cache_info().currsize == 0
    assert drawing._pil_font.cache_info().currsize == 0
    assert drawing._font_file.cache_info().currsize == 0
    assert map_module._load_tilemap_cached.cache_info().currsize == 0
    assert tmx.load_tmx.cache_info().currsize == 0


def test_public_api_exports_exist_and_are_unique():
    assert nextrpg.__version__
    names = nextrpg.__all__
    assert len(names) == len(set(names))
    missing = [name for name in names if not hasattr(nextrpg, name)]
    assert missing == []
    for name in names:
        assert getattr(nextrpg, name) is not None


def test_core_types_are_importable_from_package_root():
    assert callable(nextrpg.Game)
    assert callable(nextrpg.story)
    assert callable(nextrpg.cutscene)
    assert callable(nextrpg.map_scene)
    assert callable(nextrpg.savable)
    config = nextrpg.Config()
    assert config.window.size == nextrpg.Size(1280, 720)
    assert config.window.title == "nextrpg"
