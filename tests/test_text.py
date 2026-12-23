"""Public-seam tests for the Text leaf, TextMeasurer seam, and FixedTextMeasurer."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass

import pytest

from quippy import App
from quippy.geometry import BoxConstraints, Direction, Offset, Rect, Size
from quippy.reactive import Signal
from quippy.rendering import GlyphRun
from quippy.semantics import Semantics, SemanticsRole
from quippy.style import Color, TextStyle, Typography
from quippy.testing import FixedShapedParagraph, FixedTextMeasurer
from quippy.testing import TestHarness as Harness
from quippy.widgets import (
    Box,
    Clip,
    Composite,
    Layout,
    Opacity,
    ParagraphOptions,
    Positioned,
    RepaintBoundary,
    State,
    Text,
    TextAlign,
    TextOverflow,
    Transform,
)
from quippy.widgets import Size as SizeModifier

pytestmark = pytest.mark.harness


def test_text_constructor_validates_and_stores_options():
    style = TextStyle(font=Typography("Inter", 14.0), color=Color(0.0, 0.0, 0.0, 1.0))
    text = Text("Hello", style=style, text_align=TextAlign.CENTER, wrap=False, max_lines=2)
    assert text.text == "Hello"
    assert text.style == style
    assert text.text_align is TextAlign.CENTER
    assert text.wrap is False
    assert text.max_lines == 2
    assert text.overflow is TextOverflow.ELLIPSIS

    assert Text("x", overflow=TextOverflow.CLIP).overflow is TextOverflow.CLIP
    assert Text("x").style is not None
    assert isinstance(Text("x").style, TextStyle)
    assert not hasattr(text, "measurer")
    with pytest.raises(FrozenInstanceError):
        text.text = "Other"

    with pytest.raises(TypeError):
        Text(123)
    with pytest.raises(TypeError):
        Text(Signal("Hello"))
    with pytest.raises(TypeError):
        Text("Hello", style="style")
    with pytest.raises(TypeError):
        Text("Hello", text_align="start")
    with pytest.raises(TypeError):
        Text("Hello", wrap=1)
    with pytest.raises(TypeError):
        Text("Hello", max_lines=True)
    with pytest.raises(TypeError):
        Text("Hello", max_lines=1.0)
    with pytest.raises(ValueError):
        Text("Hello", max_lines=0)
    with pytest.raises(ValueError):
        Text("Hello", max_lines=-1)
    with pytest.raises(TypeError):
        Text("Hello", overflow="clip")
    with pytest.raises(TypeError):
        Text("Hello", measurer=object())


def _style() -> TextStyle:
    return TextStyle(
        font=Typography("Inter", 14.0),
        color=Color(0.1, 0.2, 0.3, 1.0),
    )


def test_fixed_text_measurer_wraps_measures_and_records_calls():
    measurer = FixedTextMeasurer()
    assert (measurer.char_width, measurer.line_height) == (8.0, 16.0)
    style = _style()
    paragraph = ParagraphOptions()
    loose = BoxConstraints(0.0, 80.0, 0.0, float("inf"))

    handle = measurer.shape("hello world", style, paragraph, loose, Direction.LTR)
    assert handle.size == Size(40.0, 32.0)
    assert [line.text for line in handle.lines] == ["hello", "world"]
    assert [line.rect.width for line in handle.lines] == [40.0, 40.0]
    assert [line.rect.y for line in handle.lines] == [0.0, 16.0]

    hard = measurer.shape("a\nbb\n", style, paragraph, loose, Direction.LTR)
    assert [line.text for line in hard.lines] == ["a", "bb", ""]
    assert hard.size == Size(16.0, 48.0)

    nowrap = measurer.shape(
        "hello world",
        style,
        ParagraphOptions(wrap=False),
        BoxConstraints(0.0, float("inf"), 0.0, float("inf")),
        Direction.LTR,
    )
    assert nowrap.size == Size(88.0, 16.0)
    assert [line.text for line in nowrap.lines] == ["hello world"]

    spaced = measurer.shape("a  b", style, paragraph, loose, Direction.LTR)
    assert [line.text for line in spaced.lines] == ["a  b"]
    assert spaced.size == Size(32.0, 16.0)
    leading = measurer.shape(" hello", style, paragraph, loose, Direction.LTR)
    assert [line.text for line in leading.lines] == [" hello"]
    assert leading.size == Size(48.0, 16.0)

    repeated = measurer.shape("hello world", style, paragraph, loose, Direction.LTR)
    assert repeated == handle
    assert len(measurer.shape_calls) == 6
    assert len(measurer.measure_calls) == 0

    measured = measurer.measure("hello world", style, paragraph, loose, Direction.LTR)
    assert measured == Size(40.0, 32.0)
    assert len(measurer.measure_calls) == 1
    assert len(measurer.shape_calls) == 6


def test_fixed_text_measurer_multiline_overflow_and_intrinsics():
    measurer = FixedTextMeasurer()
    style = _style()
    wide = BoxConstraints(0.0, 80.0, 0.0, float("inf"))

    ellipsis = measurer.shape(
        "one two three four five",
        style,
        ParagraphOptions(max_lines=2, overflow=TextOverflow.ELLIPSIS),
        wide,
        Direction.LTR,
    )
    assert ellipsis.size == Size(80.0, 32.0)
    assert [line.text for line in ellipsis.lines] == ["one two", "three fou…"]
    assert ellipsis.ellipsized is True
    assert ellipsis.clipped is False

    clipped = measurer.shape(
        "one two three four five",
        style,
        ParagraphOptions(max_lines=2, overflow=TextOverflow.CLIP),
        wide,
        Direction.LTR,
    )
    assert clipped.size == Size(80.0, 32.0)
    assert [line.text for line in clipped.lines] == ["one two", "three four"]
    assert clipped.clipped is True
    assert clipped.ellipsized is False

    text = "aa bbbb cc"
    assert measurer.max_intrinsic_width(text, style, ParagraphOptions(), 0.0, Direction.LTR) == 80.0
    assert measurer.min_intrinsic_width(text, style, ParagraphOptions(), 0.0, Direction.LTR) == 32.0
    nowrap = ParagraphOptions(wrap=False)
    assert measurer.min_intrinsic_width(text, style, nowrap, 0.0, Direction.LTR) == 80.0
    capped = ParagraphOptions(max_lines=2)
    assert measurer.min_intrinsic_height(text, style, capped, 24.0, Direction.LTR) == 32.0
    assert measurer.max_intrinsic_height(text, style, capped, 24.0, Direction.LTR) == 32.0
    assert (
        measurer.max_intrinsic_height(text, style, ParagraphOptions(), 24.0, Direction.LTR) == 48.0
    )


def test_fixed_text_measurer_alignment_within_settled_width_and_rtl():
    measurer = FixedTextMeasurer()
    style = _style()
    tight = BoxConstraints.tight(80.0, 16.0)

    start = measurer.shape(
        "hi",
        style,
        ParagraphOptions(text_align=TextAlign.START),
        tight,
        Direction.LTR,
    )
    assert start.size == Size(80.0, 16.0)
    assert start.lines[0].rect == Rect(0.0, 0.0, 16.0, 16.0)
    assert start.align == "left"

    end = measurer.shape(
        "hi",
        style,
        ParagraphOptions(text_align=TextAlign.END),
        tight,
        Direction.LTR,
    )
    assert end.lines[0].rect.x == 64.0
    assert end.align == "right"

    center = measurer.shape(
        "hi",
        style,
        ParagraphOptions(text_align=TextAlign.CENTER),
        tight,
        Direction.LTR,
    )
    assert center.lines[0].rect.x == 32.0
    assert center.align == "center"

    rtl_start = measurer.shape(
        "hi",
        style,
        ParagraphOptions(text_align=TextAlign.START),
        tight,
        Direction.RTL,
    )
    assert rtl_start.lines[0].rect.x == 64.0
    assert rtl_start.align == "right"

    rtl_end = measurer.shape(
        "hi",
        style,
        ParagraphOptions(text_align=TextAlign.END),
        tight,
        Direction.RTL,
    )
    assert rtl_end.lines[0].rect.x == 0.0
    assert rtl_end.align == "left"


def test_text_measure_empty_lines_trailing_newline_and_semantics_label():
    measurer = FixedTextMeasurer()
    harness = Harness(
        App(Box(Text("")), width=100, height=100, text_measurer=measurer),
    )
    try:
        harness.turn()
        tree = harness.node_tree
        assert tree is not None
        assert tree.children[0].size == Size(0.0, 16.0)
        semantics = harness.semantics_tree
        assert semantics is not None
        assert semantics.root is not None
        label_node = semantics.root.children[0]
        assert label_node.role is SemanticsRole.TEXT
        assert label_node.label == ""
    finally:
        harness.close()

    for text, expected in (
        ("hello world", Size(88.0, 16.0)),
        ("hello world", Size(40.0, 32.0)),
    ):
        cap = 100.0 if expected.height == 16.0 else 80.0
        harness = Harness(
            App(Box(Text(text)), width=cap, height=100, text_measurer=FixedTextMeasurer())
        )
        try:
            harness.turn()
            assert harness.node_tree.children[0].size == expected
        finally:
            harness.close()

    trailing = Harness(
        App(Box(Text("a\n")), width=100, height=100, text_measurer=FixedTextMeasurer())
    )
    try:
        trailing.turn()
        assert trailing.node_tree.children[0].size == Size(8.0, 32.0)
        semantics = trailing.semantics_tree
        assert semantics.root.children[0].label == "a\n"
    finally:
        trailing.close()

    explicit = Harness(
        App(
            Box(
                Text(
                    "hello",
                    semantics=Semantics(role=SemanticsRole.BUTTON, label="Explicit"),
                )
            ),
            width=100,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        explicit.turn()
        node = explicit.semantics_tree.root.children[0]
        assert node.role is SemanticsRole.BUTTON
        assert node.label == "Explicit"
    finally:
        explicit.close()


def test_text_leaf_intrinsics_and_measure_constraints():
    observed = {}

    @dataclass(frozen=True, slots=True)
    class ProbeText(Layout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            size = ctx.measure(child, BoxConstraints(0.0, 100.0, 0.0, 100.0))
            observed["min_w"] = ctx.min_intrinsic_width(child)
            observed["max_w"] = ctx.max_intrinsic_width(child)
            observed["min_h"] = ctx.min_intrinsic_height(child, 24.0)
            observed["max_h"] = ctx.max_intrinsic_height(child, 24.0)
            ctx.place(child, Offset())
            return ctx.constraints.constrain(size)

    harness = Harness(
        App(
            ProbeText(children=(Text("aa bbbb cc"),)),
            width=200,
            height=200,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        harness.turn()
        assert observed == {"min_w": 32.0, "max_w": 80.0, "min_h": 48.0, "max_h": 48.0}
    finally:
        harness.close()


def test_text_measure_uses_tight_settled_width_and_caps_max_lines():
    measurer = FixedTextMeasurer()
    harness = Harness(
        App(
            Box(
                Text(
                    "one two three four five",
                    max_lines=2,
                    overflow=TextOverflow.CLIP,
                    modifiers=(),
                )
            ),
            width=80,
            height=100,
            text_measurer=measurer,
        )
    )
    try:
        harness.turn()
        assert harness.node_tree.children[0].size == Size(80.0, 32.0)
        assert len(measurer.shape_calls) >= 1
    finally:
        harness.close()


def test_text_paints_one_glyph_run_reusing_the_measured_handle():
    measurer = FixedTextMeasurer()
    color = Color(0.25, 0.5, 0.75, 1.0)
    style = TextStyle(font=Typography("Inter", 14.0), color=color)
    harness = Harness(
        App(
            Box(
                Text(
                    "hello",
                    style=style,
                    modifiers=(Positioned(left=20.0, top=10.0, width=80.0, height=40.0),),
                )
            ),
            width=100,
            height=100,
            text_measurer=measurer,
        )
    )
    try:
        harness.turn()
        assert len(measurer.shape_calls) == 1
        assert len(measurer.measure_calls) == 0
        commands = harness.last_display_list
        assert commands is not None
        assert len(commands) == 1
        command = commands[0]
        assert isinstance(command, GlyphRun)
        assert isinstance(command.paragraph, FixedShapedParagraph)
        assert command.paragraph.size == Size(80.0, 40.0)
        assert command.origin == Offset(20.0, 10.0)
        assert command.color == color
        assert command.clip is None
        assert command.opacity == 1.0
        assert command.transform == (1.0, 1.0, 0.0, 0.0)
        assert len(measurer.shape_calls) == 1
    finally:
        harness.close()


def test_glyph_run_clip_metadata_and_paint_state_flattening():
    measurer = FixedTextMeasurer()
    style = TextStyle(
        font=Typography("Inter", 14.0),
        color=Color(1.0, 0.0, 0.0, 1.0),
    )
    clipped = Harness(
        App(
            Box(
                Text(
                    "one two three four five",
                    style=style,
                    max_lines=2,
                    overflow=TextOverflow.CLIP,
                )
            ),
            width=80,
            height=100,
            text_measurer=measurer,
        )
    )
    try:
        clipped.turn()
        command = clipped.last_display_list[0]
        assert command.clip == Rect(0.0, 0.0, 80.0, 32.0)
    finally:
        clipped.close()

    tall = Harness(
        App(
            Box(
                Text(
                    "one two three four five",
                    style=style,
                    max_lines=2,
                    overflow=TextOverflow.CLIP,
                    modifiers=(SizeModifier(height=100.0),),
                )
            ),
            width=80,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        tall.turn()
        command = tall.last_display_list[0]
        assert command.clip is not None
        assert command.clip.offset == Offset()
        assert command.clip.width == 80.0
        assert command.clip.height == 32.0
    finally:
        tall.close()

    short_metric = Harness(
        App(
            Box(
                Text(
                    "hello",
                    style=TextStyle(
                        font=Typography("Inter", 14.0, line_height=1.0),
                        color=style.color,
                    ),
                    max_lines=1,
                    overflow=TextOverflow.CLIP,
                    modifiers=(SizeModifier(height=100.0),),
                )
            ),
            width=80,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        short_metric.turn()
        command = short_metric.last_display_list[0]
        assert command.clip is not None
        assert command.clip.height == 16.0
    finally:
        short_metric.close()

    ellipsis = Harness(
        App(
            Box(
                Text(
                    "one two three four five",
                    style=style,
                    max_lines=2,
                    overflow=TextOverflow.ELLIPSIS,
                )
            ),
            width=80,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        ellipsis.turn()
        assert ellipsis.last_display_list[0].clip is None
    finally:
        ellipsis.close()

    transformed = Harness(
        App(
            Box(
                Box(
                    Text("hi", style=style),
                    modifiers=(
                        Positioned(left=10.0, top=5.0, width=40.0, height=20.0),
                        RepaintBoundary(),
                        Opacity(0.5),
                        Transform(translation=Offset(3.0, 4.0)),
                        Clip(),
                    ),
                ),
                modifiers=(
                    Opacity(0.5),
                    Transform(translation=Offset(1.0, 2.0)),
                ),
            ),
            width=100,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        transformed.turn()
        command = transformed.last_display_list[0]
        assert isinstance(command, GlyphRun)
        assert command.origin == Offset(10.0, 5.0)
        assert command.opacity == pytest.approx(0.25)
        assert command.transform == pytest.approx((1.0, 1.0, 4.0, 6.0))
        assert command.clip == Rect(14.0, 11.0, 40.0, 20.0)
    finally:
        transformed.close()

    with pytest.raises(TypeError):
        GlyphRun(paragraph=None)
    with pytest.raises(TypeError):
        GlyphRun(paragraph=object(), origin=(0.0, 0.0))
    with pytest.raises(TypeError):
        GlyphRun(paragraph=object(), color="red")


def test_text_paint_opacity_includes_color_alpha():
    color = Color(1.0, 0.0, 0.0, 0.5)
    harness = Harness(
        App(
            Box(
                Text(
                    "hello",
                    style=TextStyle(font=Typography("Inter", 14.0), color=color),
                    modifiers=(Opacity(0.5),),
                )
            ),
            width=100,
            height=100,
            text_measurer=FixedTextMeasurer(),
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.color == color
        assert command.opacity == pytest.approx(0.25)
    finally:
        harness.close()


def test_text_alignment_maps_through_runtime_direction():
    style = _style()
    cases = (
        (Direction.LTR, TextAlign.START, 0.0),
        (Direction.LTR, TextAlign.CENTER, 32.0),
        (Direction.LTR, TextAlign.END, 64.0),
        (Direction.RTL, TextAlign.START, 64.0),
        (Direction.RTL, TextAlign.END, 0.0),
    )

    for direction, align, expected_x in cases:
        harness = Harness(
            App(
                Box(
                    Text(
                        "hi",
                        style=style,
                        text_align=align,
                        modifiers=(SizeModifier(width=80.0),),
                    )
                ),
                width=100,
                height=100,
                direction=direction,
                text_measurer=FixedTextMeasurer(),
            )
        )
        try:
            harness.turn()
            command = harness.last_display_list[0]
            assert isinstance(command, GlyphRun)
            assert command.paragraph.lines[0].rect.x == expected_x
        finally:
            harness.close()


def test_text_color_only_font_metric_scale_and_measure_cache_invalidation():
    red = Color(1.0, 0.0, 0.0, 1.0)
    blue = Color(0.0, 0.0, 1.0, 1.0)
    measurer = FixedTextMeasurer()
    signals = {}

    class Root(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(red)
            state.font = Signal(Typography("Inter", 14.0))
            signals.update(color=state.color, font=state.font)
            return state

        def compose(self, state):
            yield Box(
                Text(
                    "hello",
                    style=TextStyle(font=state.font.value, color=state.color.value),
                )
            )

    harness = Harness(App(Root(), width=100, height=100, text_measurer=measurer))
    try:
        harness.turn()
        first = harness.counters
        assert first.layout_passes == 1
        assert first.paint_passes == 1
        assert len(measurer.shape_calls) == 1
        first_command = harness.last_display_list[0]
        assert first_command.color == red
        first_handle = first_command.paragraph

        signals["color"].set(blue)
        harness.turn()
        after_color = harness.counters
        assert after_color.layout_passes == first.layout_passes
        assert after_color.paint_passes == first.paint_passes + 1
        assert len(measurer.shape_calls) == 1
        color_command = harness.last_display_list[0]
        assert color_command.color == blue
        assert color_command.paragraph is first_handle

        signals["font"].set(Typography("Inter", 20.0))
        harness.turn()
        after_font = harness.counters
        assert after_font.layout_passes == after_color.layout_passes + 1
        assert after_font.paint_passes == after_color.paint_passes + 1
        assert len(measurer.shape_calls) == 2
        font_command = harness.last_display_list[0]
        assert font_command.paragraph is not first_handle

        harness.set_scale(2.0)
        harness.turn()
        after_scale = harness.counters
        assert after_scale.layout_passes == after_font.layout_passes
        assert after_scale.paint_passes == after_font.paint_passes + 1
        assert len(measurer.shape_calls) == 2
        assert harness.last_display_list[0].paragraph is font_command.paragraph
    finally:
        harness.close()


def test_text_clean_node_reuses_measure_cache_when_sibling_relayouts():
    measurer = FixedTextMeasurer()
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(20.0)
            signals.append(state.width)
            return state

        def compose(self, state):
            yield Box(
                Text("cached"),
                Box(modifiers=(SizeModifier(width=state.width.value),)),
            )

    harness = Harness(App(Root(), width=100, height=100, text_measurer=measurer))
    try:
        harness.turn()
        before = harness.counters
        assert before.layout_passes == 1
        assert len(measurer.shape_calls) == 1
        first_handle = harness.last_display_list[0].paragraph

        signals[0].set(30.0)
        harness.turn()
        after = harness.counters
        assert after.layout_passes == before.layout_passes + 1
        assert len(measurer.shape_calls) == 1
        assert harness.last_display_list[0].paragraph is first_handle
    finally:
        harness.close()
