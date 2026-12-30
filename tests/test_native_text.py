"""Native text engine, bundled font, and default native measurer tests."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

from quippy import App
from quippy.geometry import BoxConstraints, Direction, Size
from quippy.rendering import GlyphRun, RendererError, RendererInitError
from quippy.style import Color, TextStyle, Typography
from quippy.testing import (
    NativeDiagnostics,
    extension_version,
    native_diagnostics,
    package_version,
)
from quippy.testing import TestHarness as Harness
from quippy.widgets import (
    DEFAULT_FONT_FAMILY,
    Box,
    FontConfig,
    NativeTextMeasurer,
    ParagraphOptions,
    Text,
    TextAlign,
    TextOverflow,
)

pytestmark = pytest.mark.harness

_NATIVE = importlib.import_module("quippy._native")


def _layout(engine, text, **overrides):
    values = {
        "family": DEFAULT_FONT_FAMILY,
        "size": 14.0,
        "weight": 400,
        "italic": False,
        "line_height": 1.4,
        "letter_spacing": 0.0,
        "align": TextAlign.START,
        "wrap": True,
        "max_lines": None,
        "overflow": TextOverflow.ELLIPSIS,
        "direction": Direction.LTR,
        "width": None,
    }
    values.update(overrides)
    return engine.layout(text, **values)


def _intrinsic(engine, method, text, value, **overrides):
    values = {
        "family": DEFAULT_FONT_FAMILY,
        "size": 14.0,
        "weight": 400,
        "italic": False,
        "line_height": 1.4,
        "letter_spacing": 0.0,
        "align": TextAlign.START,
        "wrap": True,
        "max_lines": None,
        "overflow": TextOverflow.ELLIPSIS,
        "direction": Direction.LTR,
    }
    values.update(overrides)
    value_name = "height" if method.endswith("_width") else "width"
    return getattr(engine, method)(text, **values, **{value_name: value})


def test_extension_version_diagnostics_and_lockstep_check():
    assert _NATIVE.__version__ == importlib.import_module("quippy").__version__
    assert package_version() == importlib.import_module("quippy").__version__
    assert extension_version() == _NATIVE.__version__
    diagnostics = native_diagnostics()
    assert isinstance(diagnostics, NativeDiagnostics)
    assert diagnostics.package_version == package_version()
    assert diagnostics.extension_version == _NATIVE.__version__

    script = (
        "import quippy\n"
        "quippy.__version__ = '999.0.0'\n"
        "try:\n"
        "    import quippy._native\n"
        "except ImportError as error:\n"
        "    assert '999.0.0' in str(error)\n"
        "    assert quippy.__version__ in str(error)\n"
        "else:\n"
        "    raise AssertionError('mismatch did not raise ImportError')\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


def test_native_error_hierarchy_exports():
    assert issubclass(RendererInitError, RendererError)
    assert _NATIVE.RendererInitError is RendererInitError
    assert _NATIVE.RendererError is RendererError


def test_font_config_and_public_constants_validate():
    assert DEFAULT_FONT_FAMILY == "Inter"
    assert FontConfig() == FontConfig(system_fonts=True, files=())
    assert FontConfig(system_fonts=False).system_fonts is False
    assert FontConfig(files=("a.ttf", Path("b.ttf"))).files == ("a.ttf", Path("b.ttf"))

    with pytest.raises(TypeError):
        FontConfig(system_fonts="yes")
    with pytest.raises(TypeError):
        FontConfig(files="font.ttf")
    with pytest.raises(TypeError):
        FontConfig(files=(123,))
    with pytest.raises(TypeError):
        App(Box(), fonts="fonts")


def test_native_engine_construction_validates_font_files(tmp_path):
    with pytest.raises(OSError):
        _ = _NATIVE.NativeTextEngine(system_fonts=False, files=(str(tmp_path / "missing.ttf"),))

    bad = tmp_path / "bad.ttf"
    bad.write_bytes(b"not a font file")
    with pytest.raises(ValueError):
        _ = _NATIVE.NativeTextEngine(system_fonts=False, files=(bad,))

    empty = tmp_path / "empty.ttf"
    empty.write_bytes(b"")
    with pytest.raises(ValueError):
        _ = _NATIVE.NativeTextEngine(system_fonts=False, files=(str(empty),))

    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    assert engine.cache_stats().capacity == 512
    assert engine.cache_stats().size == 0


def test_native_layout_metrics_wrapping_alignment_ellipsis_clip_and_bidi():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    line_height = 14.0 * 1.4

    empty = _layout(engine, "")
    assert empty.size[0] == pytest.approx(0.0, abs=1e-4)
    assert empty.size[1] == pytest.approx(line_height, abs=1e-3)

    trailing = _layout(engine, "a\n")
    assert trailing.size[1] == pytest.approx(line_height * 2.0, abs=1e-3)

    single = _layout(engine, "hello")
    assert single.size[0] > 0.0
    assert single.size[1] == pytest.approx(line_height, abs=1e-3)

    wrapped = _layout(engine, "hello world again", width=45.0)
    assert wrapped.size[1] > single.size[1]

    no_wrap = _layout(engine, "hello world again", wrap=False)
    assert no_wrap.size[1] == pytest.approx(line_height, abs=1e-3)
    assert no_wrap.size[0] > _layout(engine, "hello", wrap=False).size[0]

    capped_ellipsis = _layout(
        engine,
        "hello world again and again",
        width=45.0,
        max_lines=1,
        overflow=TextOverflow.ELLIPSIS,
    )
    assert capped_ellipsis.size[1] == pytest.approx(line_height, abs=1e-3)
    assert capped_ellipsis.size[0] <= 45.0 + 1e-3

    capped_clip = _layout(
        engine,
        "hello world again and again",
        width=45.0,
        max_lines=1,
        overflow=TextOverflow.CLIP,
    )
    assert capped_clip.size[1] == pytest.approx(line_height, abs=1e-3)
    assert capped_clip.size[0] <= 45.0 + 1e-3

    start = _layout(engine, "hello", direction=Direction.LTR, align=TextAlign.START, width=200.0)
    center = _layout(engine, "hello", direction=Direction.LTR, align=TextAlign.CENTER, width=200.0)
    end = _layout(engine, "hello", direction=Direction.LTR, align=TextAlign.END, width=200.0)
    rtl_start = _layout(
        engine, "hello", direction=Direction.RTL, align=TextAlign.START, width=200.0
    )
    assert start.size == center.size == end.size == rtl_start.size

    rtl_text = _layout(engine, "مرحبا بالعالم", direction=Direction.RTL, width=120.0)
    assert rtl_text.size[0] > 0.0
    assert rtl_text.size[1] >= line_height - 1e-3

    spaced = _layout(engine, "hello", letter_spacing=2.0)
    assert spaced.size[0] > single.size[0]


def test_native_engine_intrinsics_match_layout_contract():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    line_height = 14.0 * 1.4
    text = "aa bbbb cc"

    max_w = _intrinsic(engine, "max_intrinsic_width", text, 0.0)
    min_w = _intrinsic(engine, "min_intrinsic_width", text, 0.0)
    assert max_w > min_w > 0.0

    no_wrap = _intrinsic(engine, "min_intrinsic_width", text, 0.0, wrap=False)
    no_wrap_max = _intrinsic(engine, "max_intrinsic_width", text, 0.0, wrap=False)
    assert no_wrap == pytest.approx(no_wrap_max)

    wrapped = _layout(engine, text, width=50.0)
    max_h = _intrinsic(engine, "max_intrinsic_height", text, 50.0)
    min_h = _intrinsic(engine, "min_intrinsic_height", text, 50.0)
    assert min_h == pytest.approx(max_h)
    assert max_h == pytest.approx(wrapped.size[1])

    capped_h = _intrinsic(engine, "max_intrinsic_height", text, 50.0, max_lines=1)
    assert capped_h == pytest.approx(line_height, abs=1e-3)

    long_w = _intrinsic(engine, "max_intrinsic_width", "one\nlonger line", 0.0)
    long_only = _intrinsic(engine, "max_intrinsic_width", "longer line", 0.0)
    assert long_w == pytest.approx(long_only)


def test_native_intrinsics_mixed_arguments_and_hard_line_ellipsis():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    layout_fields = (
        "hello world",
        DEFAULT_FONT_FAMILY,
        14.0,
        400,
        False,
        1.4,
        0.0,
        TextAlign.START,
        True,
        None,
        TextOverflow.ELLIPSIS,
        Direction.LTR,
    )
    mixed = engine.min_intrinsic_width(*layout_fields, height=0.0)
    expected = _intrinsic(engine, "min_intrinsic_width", "hello world", 0.0)
    assert mixed == pytest.approx(expected)
    with pytest.raises(TypeError):
        _ = engine.min_intrinsic_width(*layout_fields, width=0.0)

    clip = _layout(
        engine,
        "aaaa\nbbbb",
        max_lines=1,
        overflow=TextOverflow.CLIP,
    )
    ellipsis = _layout(
        engine,
        "aaaa\nbbbb",
        max_lines=1,
        overflow=TextOverflow.ELLIPSIS,
    )
    assert ellipsis.size[1] == pytest.approx(14.0 * 1.4, abs=1e-3)
    assert ellipsis.size[0] > clip.size[0]


def test_native_font_fallback_missing_glyph_tofu_and_custom_font_error():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    inter = _layout(engine, "Hello", family=DEFAULT_FONT_FAMILY)
    unknown = _layout(engine, "Hello", family="Definitely Not A Font")
    assert unknown.size == inter.size

    missing = _layout(engine, "\U0010ffff", family=DEFAULT_FONT_FAMILY)
    assert missing.size[1] == pytest.approx(14.0 * 1.4, abs=1e-3)
    assert missing.size[0] >= 0.0


def test_native_cache_lru_stats_key_invariants_and_handle_lifetime():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    first = _layout(engine, "cache me")
    stats = engine.cache_stats()
    assert (stats.hits, stats.misses, stats.evictions, stats.size, stats.capacity) == (
        0,
        1,
        0,
        1,
        512,
    )

    second = _layout(engine, "cache me")
    stats = engine.cache_stats()
    assert second.size == first.size
    assert (stats.hits, stats.misses, stats.evictions, stats.size) == (1, 1, 0, 1)

    # Different width/family/align are distinct keys; color/scale are not inputs.
    _layout(engine, "cache me", width=100.0)
    _layout(engine, "cache me", family="Other")
    _layout(engine, "cache me", align=TextAlign.END)
    stats = engine.cache_stats()
    assert stats.misses == 4
    assert stats.size == 4

    held = _layout(engine, "held handle")
    held_size = held.size
    for index in range(513):
        _layout(engine, f"unique {index}")
    stats = engine.cache_stats()
    assert stats.size == 512
    assert stats.evictions >= 1
    assert held.size == held_size

    with pytest.raises(AttributeError):
        _ = setattr(held, "size", (1.0, 1.0))


def test_native_layout_argument_validation():
    engine = _NATIVE.NativeTextEngine(system_fonts=False, files=())
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", size=0.0)
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", size=float("nan"))
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", line_height=0.0)
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", width=float("inf"))
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", width=-1.0)
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", weight=0)
    with pytest.raises(TypeError):
        _ = _layout(engine, "x", weight=True)
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", max_lines=0)
    with pytest.raises(TypeError):
        _ = _layout(engine, "x", max_lines=True)
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", align="left")
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", overflow="bogus")
    with pytest.raises(ValueError):
        _ = _layout(engine, "x", direction="ttb")
    with pytest.raises(TypeError):
        _ = _layout(engine, "x", italic=1)
    with pytest.raises(TypeError):
        _ = _layout(engine, "x", wrap=1)


def test_default_native_measurer_wires_into_app_and_reuses_handles():
    measurer = NativeTextMeasurer(FontConfig(system_fonts=False))
    assert isinstance(measurer, NativeTextMeasurer)
    style = TextStyle(font=Typography(DEFAULT_FONT_FAMILY, 14.0), color=Color(0.0, 0.0, 0.0, 1.0))
    harness = Harness(
        App(
            Box(Text("hello world", style=style)),
            width=200,
            height=100,
            fonts=FontConfig(system_fonts=False),
        )
    )
    try:
        harness.turn()
        node = harness.node_tree.children[0]
        assert isinstance(node.size, Size)
        assert node.size.width > 0.0
        assert node.size.height > 0.0
        command = harness.last_display_list[0]
        assert isinstance(command, GlyphRun)
        assert isinstance(command.paragraph, _NATIVE.NativeShapedParagraph)
        stats = harness.app.text_measurer.cache_stats()
        assert stats.capacity == 512
        assert stats.size >= 1
        assert stats.misses >= 1
    finally:
        harness.close()


def test_native_measurer_shape_measure_and_intrinsics_protocol():
    measurer = NativeTextMeasurer(FontConfig(system_fonts=False))
    style = TextStyle(font=Typography(DEFAULT_FONT_FAMILY, 14.0), color=Color(0.0, 0.0, 0.0, 1.0))
    paragraph = ParagraphOptions()
    constraints = BoxConstraints(0.0, 120.0, 0.0, float("inf"))
    handle = measurer.shape("hello world", style, paragraph, constraints, Direction.LTR)
    assert isinstance(handle, _NATIVE.NativeShapedParagraph)
    measured = measurer.measure("hello world", style, paragraph, constraints, Direction.LTR)
    assert measured == constraints.constrain(Size(*handle.size))
