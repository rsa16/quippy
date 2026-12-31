"""Glyph runs drawn by the native renderer: ownership, order, rasterization and atlases."""

from collections.abc import Iterable
from pathlib import Path

import pytest

from quippy.geometry import Direction, Offset, Rect, Size
from quippy.rendering import (
    Fill,
    Fragment,
    GlyphRun,
    PaintState,
    ReferenceComposer,
    RendererClosedError,
    RendererInitError,
    RenderError,
    SceneEntry,
    SceneUpdate,
)
from quippy.style import Color
from quippy.testing import FixedShapedParagraph, OffscreenRenderer
from quippy.widgets import FontConfig, TextAlign, TextOverflow

pytestmark = [pytest.mark.harness, pytest.mark.gpu]

WHITE = Color(1.0, 1.0, 1.0, 1.0)
BLACK = Color(0.0, 0.0, 0.0, 1.0)
RED = Color(1.0, 0.0, 0.0, 1.0)

FONTS = Path(__file__).parent / "fonts"
FIXTURES = FontConfig(
    system_fonts=False,
    files=(FONTS / "quippy-fixture.ttf", FONTS / "quippy-fixture-emoji.ttf"),
)

Pixel = tuple[int, int]


def _pixels(data: bytes, width: int) -> dict[Pixel, tuple[int, int, int]]:
    """The RGB of every pixel that differs from the white background."""
    return {
        (index % width, index // width): (
            data[index * 4],
            data[index * 4 + 1],
            data[index * 4 + 2],
        )
        for index in range(len(data) // 4)
        if data[index * 4 : index * 4 + 3] != b"\xff\xff\xff"
    }


def _bounds(pixels: Iterable[Pixel]) -> tuple[int, int, int, int]:
    xs, ys = [x for x, _ in pixels], [y for _, y in pixels]
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def _draw(renderer: OffscreenRenderer, *commands, width: int = 64):
    renderer.render(commands)
    return _pixels(renderer.readback_rgba(), width)


def test_glyph_run_draws_the_probed_paragraph_at_its_origin():
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("H", size=20.0)
        ink = _draw(renderer, GlyphRun(probe.paragraph, Offset(10, 8), BLACK))

    width, height = probe.size
    assert ink
    assert all(10 <= x <= 10 + width and 8 <= y <= 8 + height for x, y in ink)
    assert probe.paragraph.size == probe.size


def test_shaped_paragraph_exposes_only_its_size():
    with OffscreenRenderer(1, 1) as renderer:
        paragraph = renderer.text_engine.layout("x").paragraph

    assert [name for name in dir(paragraph) if not name.startswith("__")] == ["size"]


def _foreign_paragraph() -> object:
    with OffscreenRenderer(1, 1) as other:
        return other.text_engine.layout("x").paragraph


@pytest.mark.parametrize(
    "paragraph",
    [
        _foreign_paragraph,
        object,
        lambda: FixedShapedParagraph("x", Size(1.0, 1.0), (), "left"),
    ],
    ids=["other-engine", "not-a-paragraph", "fake-paragraph"],
)
@pytest.mark.parametrize("retained", [False, True], ids=["direct", "retained"])
def test_foreign_paragraphs_are_rejected_before_drawing(paragraph, retained):
    commands = (Fill(Rect(0, 0, 4, 4)), GlyphRun(paragraph()))

    with OffscreenRenderer(4, 4) as renderer:
        with pytest.raises(RenderError, match="paragraph"):
            if retained:
                renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(Fragment(1, commands),)))
            else:
                renderer.render(commands)

        with pytest.raises(RendererClosedError):
            renderer.readback_rgba()


def test_glyphs_and_shapes_paint_in_display_list_order():
    box = Rect(0, 0, 64, 48)
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("H", size=32.0)
        text = GlyphRun(probe.paragraph, Offset(8, 2), BLACK)
        red = GlyphRun(probe.paragraph, Offset(8, 2), RED)
        alone = _draw(renderer, text)
        covered = _draw(renderer, text, Fill(box, color=WHITE))
        over = _draw(renderer, Fill(box, color=BLACK), red)
        sandwich = _draw(
            renderer, text, Fill(box, color=WHITE), red, Fill(box, 0, RED, opacity=0.0)
        )

    assert covered == {}
    assert any(color == (255, 0, 0) for color in over.values())
    assert set(sandwich) == set(alone)
    assert (255, 0, 0) in sandwich.values()


def test_grayscale_glyphs_are_antialiased_without_color_fringes():
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("O", size=32.0)
        ink = _draw(renderer, GlyphRun(probe.paragraph, Offset(8, 2), BLACK))

    assert (0, 0, 0) in ink.values()
    assert any(0 < red < 255 for red, _, _ in ink.values())
    assert all(red == green == blue for red, green, blue in ink.values())


def test_color_and_opacity_apply_to_glyph_masks():
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("I", size=32.0, weight=900)
        run = GlyphRun(probe.paragraph, Offset(8, 2), BLACK)
        solid = _draw(renderer, run)
        faded = _draw(renderer, GlyphRun(probe.paragraph, Offset(8, 2), BLACK, opacity=0.5))

    assert min(red for red, _, _ in solid.values()) == 0
    # Half-covering black over white is 188 in sRGB, blended in linear light.
    assert min(red for red, _, _ in faded.values()) == pytest.approx(188, abs=2)


@pytest.mark.parametrize(("opacity", "red", "blue"), [(1.0, 23, 23), (0.5, 189, 189)])
def test_color_glyphs_keep_their_colors_and_fade_with_opacity(opacity, red, blue):
    with OffscreenRenderer(64, 48, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("\U0001f600", size=40.0)
        run = GlyphRun(probe.paragraph, Offset(4, 2), BLACK, opacity=opacity)
        colors = set(_draw(renderer, run).values())

    assert probe.lines[0].glyphs[0].color
    # The rasterizer composites color layers slightly short of opaque.
    assert any(color == pytest.approx((254, red, red), abs=2) for color in colors)
    assert any(color == pytest.approx((blue, blue, 254), abs=2) for color in colors)


def test_scale_only_changes_rerasterize_the_same_shaped_paragraph():
    with OffscreenRenderer(64, 48, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("\u4e00", size=20.0)
        before = renderer.text_engine.cache_stats()
        one = _draw(renderer, GlyphRun(probe.paragraph, Offset(2, 2), BLACK))
        twice = _draw(
            renderer,
            GlyphRun(probe.paragraph, Offset(2, 2), BLACK, transform=(2.0, 2.0, 0.0, 0.0)),
        )
        after = renderer.text_engine.cache_stats()

    with OffscreenRenderer(64, 48, scale=2.0, font_config=FIXTURES) as doubled:
        dense = doubled.text_engine.layout("\u4e00", size=20.0)
        window = _draw(doubled, GlyphRun(dense.paragraph, Offset(2, 2), BLACK))

    left, top, right, bottom = _bounds(one)
    assert _bounds(twice) == pytest.approx((left * 2, top * 2, right * 2, bottom * 2), abs=1)
    assert window == twice
    assert dense.size == probe.size
    assert (after.hits, after.misses) == (before.hits, before.misses)


@pytest.mark.parametrize(("scale_x", "scale_y"), [(3.0, 1.0), (1.0, 2.0)])
def test_unequal_scales_stretch_glyphs_on_both_axes(scale_x, scale_y):
    with OffscreenRenderer(64, 48, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("\u4e00", size=16.0)
        left, top, right, bottom = _bounds(
            _draw(renderer, GlyphRun(probe.paragraph, Offset(2, 2), BLACK))
        )
        transform = (scale_x, scale_y, 0.0, 0.0)
        stretched = _bounds(
            _draw(renderer, GlyphRun(probe.paragraph, Offset(2, 2), BLACK, transform=transform))
        )

    expected = (left * scale_x, top * scale_y, right * scale_x, bottom * scale_y)
    assert stretched == pytest.approx(expected, abs=2)


def test_stretched_text_is_clipped_and_keeps_paint_order():
    stretch = (3.0, 1.0, 0.0, 0.0)
    with OffscreenRenderer(64, 48, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("\u4e00", size=16.0)
        run = GlyphRun(
            probe.paragraph, Offset(2, 2), BLACK, clip=Rect(0, 0, 20, 48), transform=stretch
        )
        clipped = _draw(renderer, run)
        covered = _draw(renderer, run, Fill(Rect(0, 0, 64, 48), color=WHITE))

    assert _bounds(clipped)[2] == 20
    assert covered == {}


def test_clip_overflow_never_paints_past_max_lines():
    with OffscreenRenderer(64, 64) as renderer:
        probe = renderer.text_engine.layout(
            "HH HH HH",
            size=20.0,
            width=34.0,
            line_height=1.0,
            max_lines=1,
            overflow=TextOverflow.CLIP,
        )
        ink = _draw(renderer, GlyphRun(probe.paragraph, Offset(0, 0), BLACK))

    assert len(probe.lines) == 1
    assert ink and _bounds(ink)[3] <= 20


def test_glyphs_are_reused_across_frames():
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("Quippy", size=16.0)
        run = GlyphRun(probe.paragraph, Offset(2, 2), BLACK)
        first = _draw(renderer, run)
        renderer.present()

        assert _draw(renderer, run) == first


@pytest.mark.parametrize("scale", [200.0, 1e6], ids=["past-the-atlas", "absurd"])
def test_glyphs_too_large_for_the_atlas_raise_render_error(scale):
    with OffscreenRenderer(8, 8) as renderer:
        probe = renderer.text_engine.layout("H", size=64.0)
        transform = (scale, scale, 0.0, 0.0)

        with pytest.raises(RenderError, match="atlas"):
            renderer.render((GlyphRun(probe.paragraph, transform=transform),))

        with pytest.raises(RendererClosedError):
            renderer.render(())


def test_text_probe_reports_lines_glyphs_and_cache_stats():
    with OffscreenRenderer(1, 1) as renderer:
        probe = renderer.text_engine.layout("ab cd", size=10.0, width=18.0, line_height=2.0)
        stats = renderer.text_engine.cache_stats()

    assert [line.text for line in probe.lines] == ["ab cd", "ab cd"]
    assert [(line.y, line.height) for line in probe.lines] == [(0.0, 20.0), (20.0, 20.0)]
    assert probe.size[1] == 40.0
    first = probe.lines[0]
    assert len(first.glyphs) >= 2
    assert first.glyphs[0].x == 0.0 and first.glyphs[1].x == pytest.approx(first.glyphs[0].width)
    assert {glyph.family for line in probe.lines for glyph in line.glyphs} == {"Inter Variable"}
    assert (stats.misses, stats.size) == (1, 1)


def test_rtl_runs_are_reordered_within_a_bidi_line():
    with OffscreenRenderer(1, 1, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("ab \u05d0\u05d1\u05d2", size=10.0)
        hebrew = renderer.text_engine.layout(
            "\u05d0\u05d1", size=10.0, width=100.0, direction=Direction.RTL
        )

    (line,) = probe.lines
    rtl = [glyph for glyph in line.glyphs if glyph.rtl]
    assert not line.rtl
    assert [glyph.family for glyph in rtl] == ["Quippy Fixture"] * 3
    assert [glyph.x for glyph in rtl] == sorted(glyph.x for glyph in rtl)
    assert min(glyph.x for glyph in rtl) > max(g.x for g in line.glyphs if not g.rtl)
    assert hebrew.lines[0].rtl
    assert hebrew.lines[0].x == pytest.approx(80.0)


def test_cjk_and_emoji_fall_back_to_the_fixture_fonts():
    with OffscreenRenderer(1, 1, font_config=FIXTURES) as renderer:
        probe = renderer.text_engine.layout("a\u4e00\u4e8c\U0001f600", size=10.0, wrap=False)

    glyphs = probe.lines[0].glyphs
    assert [glyph.family for glyph in glyphs] == [
        "Inter Variable",
        "Quippy Fixture",
        "Quippy Fixture",
        "Quippy Fixture Emoji",
    ]
    assert [glyph.width for glyph in glyphs[1:]] == [10.0, 10.0, 10.0]
    assert [glyph.color for glyph in glyphs] == [False, False, False, True]
    assert all(glyph.glyph_id != 0 for glyph in glyphs)


def test_missing_glyphs_are_tofu_and_still_draw():
    with OffscreenRenderer(64, 48) as renderer:
        probe = renderer.text_engine.layout("\u4e00", size=20.0, wrap=False)
        ink = _draw(renderer, GlyphRun(probe.paragraph, Offset(2, 2), BLACK))

    (glyph,) = probe.lines[0].glyphs
    assert glyph.glyph_id == 0
    assert glyph.width > 0.0
    assert ink


def test_alignment_places_lines_within_the_layout_width():
    with OffscreenRenderer(1, 1, font_config=FIXTURES) as renderer:
        starts = [
            renderer.text_engine.layout("\u4e00", size=10.0, width=50.0, align=align).lines[0].x
            for align in (TextAlign.START, TextAlign.CENTER, TextAlign.END)
        ]

    assert starts == [0.0, 20.0, 40.0]


def _scene(renderer: OffscreenRenderer):
    probe = renderer.text_engine.layout("Ag", size=18.0)
    run = GlyphRun(probe.paragraph, Offset(2, 1), BLACK)
    state = PaintState(clip=Rect(0, 0, 40, 40), opacity=0.5, transform=(1.5, 1.5, 1.0, 0.0))
    return SceneUpdate(
        SceneEntry(1),
        upserts=(
            Fragment(
                1, (Fill(Rect(0, 0, 30, 20), color=RED), SceneEntry(2, state, Offset(4, 6)), run)
            ),
            Fragment(2, (run, Fill(Rect(0, 0, 10, 10), color=RED), run)),
        ),
    )


def test_retained_glyph_runs_match_direct_rendering_through_cache_updates():
    composer = ReferenceComposer()

    with OffscreenRenderer(48, 48) as retained, OffscreenRenderer(48, 48) as direct:
        update = _scene(retained)
        other = _scene(direct)
        # The paragraphs differ only in owner; compose with the direct renderer's.
        steps = [
            (update, other),
            (SceneUpdate(SceneEntry(1)), SceneUpdate(SceneEntry(1))),
            (
                SceneUpdate(SceneEntry(1, offset=Offset(3, 3))),
                SceneUpdate(SceneEntry(1, offset=Offset(3, 3))),
            ),
        ]

        for index, (step, mirrored) in enumerate(steps):
            retained.update_scene(step)
            direct.render(composer.apply(mirrored))
            assert retained.readback_rgba() == direct.readback_rgba()

            if index == 0:
                # Evict the paragraph from the engine's LRU; the fragment keeps it.
                for filler in range(513):
                    retained.text_engine.layout(f"filler {filler}")

        assert retained.text_engine.cache_stats().evictions >= 1
        assert _pixels(retained.readback_rgba(), 48)


def test_rebuilt_fragments_are_ownership_checked():
    with OffscreenRenderer(48, 48) as renderer:
        renderer.update_scene(_scene(renderer))
        rebuilt = Fragment(2, (GlyphRun(_foreign_paragraph()),))

        with pytest.raises(RenderError, match="different text engine"):
            renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(rebuilt,)))


def test_faded_text_is_sized_by_what_it_rasterizes_not_its_layout_size():
    with OffscreenRenderer(32, 32) as renderer:
        probe = renderer.text_engine.layout("H", size=300_000.0)
        run = GlyphRun(probe.paragraph, color=BLACK, opacity=0.5, transform=(5e-5, 5e-5, 0.0, 0.0))

        renderer.render((run,))

        assert renderer.text_engine.layout("still usable").size[0] > 0.0


def test_targets_past_the_atlas_limit_name_it():
    with pytest.raises(RendererInitError, match="8192"):
        OffscreenRenderer(8193, 4)
