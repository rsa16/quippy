"""Public-seam tests for style values, variants, themes, and Box shape paint."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from quippy import App
from quippy.geometry import Offset, Size
from quippy.reactive import Signal
from quippy.rendering import DropShadow, Fill, UniformBorder
from quippy.runtime import Runtime
from quippy.style import (
    UNSET,
    Border,
    Color,
    InteractionState,
    Shadow,
    SurfaceStyle,
    SurfaceStylePatch,
    TextStyle,
    TextStylePatch,
    Typography,
    resolve_style,
)
from quippy.testing import FakePlatformBackend, RecordingRendererBackend, TestHarness
from quippy.theme import (
    ColorTokens,
    SpacingTokens,
    ThemeData,
    TypographyTokens,
    theme,
)
from quippy.widgets import Box, Composite, Leaf, State, Theme

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class TextStyleLeaf(Leaf):
    def measure(self, ctx):
        style = self.style
        assert isinstance(style, TextStyle)
        assert style.font is not None
        return ctx.constraints.constrain(Size(style.font.size, style.font.size))


def test_style_value_objects_validate_fields_and_ranges():
    red = Color(1.0, 0.0, 0.0, 1.0)
    assert red == Color.hex("#FF0000")
    assert Color.hex("#FF000080").a == 128 / 255
    for value in ("#fff", "#GGGGGG", "FF0000", "#FF0000000"):
        with pytest.raises(ValueError):
            Color.hex(value)
    with pytest.raises(TypeError):
        Color.hex(0xFF0000)
    for kwargs in (
        {"r": 1.5},
        {"g": -0.1},
        {"b": float("nan")},
        {"a": float("inf")},
    ):
        channels = {"r": 0.0, "g": 0.0, "b": 0.0, "a": 1.0}
        channels.update(kwargs)
        with pytest.raises(ValueError):
            Color(**channels)

    typography = Typography("Inter", 14.0)
    assert (typography.family, typography.size, typography.weight) == ("Inter", 14.0, 400)
    assert (typography.italic, typography.line_height, typography.letter_spacing) == (
        False,
        1.4,
        0.0,
    )
    with pytest.raises(TypeError):
        Typography(123, 14.0)
    with pytest.raises(TypeError):
        Typography("Inter", "14")
    with pytest.raises(TypeError):
        Typography("Inter", 14.0, weight=True)
    with pytest.raises(TypeError):
        Typography("Inter", 14.0, weight=400.0)
    with pytest.raises(TypeError):
        Typography("Inter", 14.0, italic=1)
    for kwargs in (
        {"family": ""},
        {"size": 0.0},
        {"size": float("nan")},
        {"weight": 0},
        {"weight": 1001},
        {"line_height": 0.0},
        {"letter_spacing": float("inf")},
    ):
        fields = {
            "family": "Inter",
            "size": 14.0,
            "weight": 400,
            "italic": False,
            "line_height": 1.4,
            "letter_spacing": 0.0,
        }
        fields.update(kwargs)
        with pytest.raises(ValueError):
            Typography(**fields)

    border = Border(2.0, red)
    assert (border.width, border.color) == (2.0, red)
    with pytest.raises(TypeError):
        Border("2", red)
    with pytest.raises(TypeError):
        Border(2.0, (1.0, 0.0, 0.0, 1.0))
    with pytest.raises(ValueError):
        Border(0.0, red)
    with pytest.raises(ValueError):
        Border(float("inf"), red)

    shadow = Shadow(Offset(1.0, 2.0), 4.0, red)
    assert (shadow.offset, shadow.blur, shadow.color) == (Offset(1.0, 2.0), 4.0, red)
    with pytest.raises(TypeError):
        Shadow((1.0, 2.0), 4.0, red)
    with pytest.raises(TypeError):
        Shadow(Offset(), 4.0, "red")
    with pytest.raises(ValueError):
        Shadow(Offset(), -1.0, red)
    with pytest.raises(ValueError):
        Shadow(Offset(), float("nan"), red)

    assert SurfaceStyle().fill is None
    assert SurfaceStyle().border is None
    assert SurfaceStyle().radius == 0.0
    assert SurfaceStyle().shadow is None
    with pytest.raises(TypeError):
        SurfaceStyle(fill=(1.0, 0.0, 0.0, 1.0))
    with pytest.raises(TypeError):
        SurfaceStyle(border=red)
    with pytest.raises(TypeError):
        SurfaceStyle(shadow=red)
    with pytest.raises(ValueError):
        SurfaceStyle(radius=-1.0)
    with pytest.raises(ValueError):
        SurfaceStyle(radius=float("nan"))

    complete_text = TextStyle(font=typography, color=red)
    assert complete_text.font == typography
    assert complete_text.color == red
    with pytest.raises(TypeError):
        TextStyle(font="Inter", color=red)
    with pytest.raises(TypeError):
        TextStyle(font=typography, color="red")

    for value in (typography, border, shadow, SurfaceStyle(), complete_text):
        assert hasattr(type(value), "__slots__")
        with pytest.raises((AttributeError, TypeError)):
            value.extra = 1


def test_complete_styles_copy_without_mutation_and_reject_none():
    red = Color(1.0, 0.0, 0.0, 1.0)
    blue = Color(0.0, 0.0, 1.0, 1.0)
    border = Border(1.0, red)
    shadow = Shadow(Offset(), 2.0, red)
    surface = SurfaceStyle(fill=red, border=border, radius=3.0, shadow=shadow)
    copied = surface.copy(fill=blue, radius=4.0)
    assert copied == SurfaceStyle(fill=blue, border=border, radius=4.0, shadow=shadow)
    assert surface.fill == red
    assert surface.radius == 3.0
    assert surface.copy(fill=None).fill is None
    assert surface.copy(border=None).border is None
    assert surface.copy(shadow=None).shadow is None
    with pytest.raises(TypeError):
        surface.copy(red)
    with pytest.raises(TypeError):
        surface.copy(unknown=1)

    typography = Typography("Inter", 14.0)
    text = TextStyle(font=typography, color=red)
    assert text.copy(color=blue) == TextStyle(font=typography, color=blue)
    assert text.color == red
    with pytest.raises(ValueError):
        text.copy(font=None)
    with pytest.raises(ValueError):
        text.copy(color=None)
    with pytest.raises(TypeError):
        text.copy(red)
    with pytest.raises(TypeError):
        text.copy(unknown=1)


def test_widget_style_rejects_wrong_types_and_callables():
    with pytest.raises(TypeError):
        Box(style=Color(1.0, 0.0, 0.0, 1.0))
    with pytest.raises(TypeError):
        Box(style=lambda state: SurfaceStyle())
    with pytest.raises(TypeError):
        Box(style=SurfaceStylePatch(fill=Color(1.0, 0.0, 0.0, 1.0)))
    with pytest.raises(TypeError):
        Box(style=TextStyle(font=Typography("Inter", 14.0), color=Color(1.0, 0.0, 0.0)))


def test_patches_use_unset_and_resolve_surface_style_precedence():
    red = Color(1.0, 0.0, 0.0, 1.0)
    green = Color(0.0, 1.0, 0.0, 1.0)
    blue = Color(0.0, 0.0, 1.0, 1.0)
    border = Border(1.0, red)
    shadow = Shadow(Offset(), 1.0, red)
    patch = SurfaceStylePatch()
    assert patch.fill is UNSET
    assert patch.border is UNSET
    assert patch.radius is UNSET
    assert patch.shadow is UNSET
    assert SurfaceStylePatch(fill=None).fill is None
    with pytest.raises(TypeError):
        SurfaceStylePatch(fill="red")
    with pytest.raises(TypeError):
        SurfaceStylePatch(radius=None)
    with pytest.raises(ValueError):
        SurfaceStylePatch(radius=-1.0)

    normal = SurfaceStyle(fill=red, border=border, radius=2.0, shadow=shadow)
    state = InteractionState(hovered=True, pressed=True, disabled=True)
    hover = SurfaceStylePatch(fill=green, radius=5.0)
    pressed = SurfaceStylePatch(fill=blue, border=None)
    disabled = SurfaceStylePatch(shadow=None, radius=7.0)
    resolved = resolve_style(
        normal,
        state,
        hover=hover,
        pressed=pressed,
        disabled=disabled,
    )
    assert resolved == SurfaceStyle(fill=blue, border=None, radius=7.0, shadow=None)
    assert normal == SurfaceStyle(fill=red, border=border, radius=2.0, shadow=shadow)
    assert hover.fill == green
    assert pressed.border is None

    assert (
        resolve_style(
            normal,
            InteractionState(hovered=False, pressed=False, disabled=False),
            hover=hover,
            pressed=pressed,
            disabled=disabled,
        )
        == normal
    )
    assert resolve_style(
        normal,
        InteractionState(pressed=True),
        hover=SurfaceStylePatch(fill=green),
        pressed=SurfaceStylePatch(radius=9.0),
    ) == SurfaceStyle(fill=red, border=border, radius=9.0, shadow=shadow)
    assert (
        resolve_style(
            normal,
            InteractionState(disabled=True),
            disabled=SurfaceStylePatch(fill=green),
        ).fill
        == green
    )
    with pytest.raises(TypeError):
        InteractionState(hovered=1)
    with pytest.raises(TypeError):
        resolve_style(normal, InteractionState(), hover=TextStylePatch())


def test_theme_presets_and_token_group_copies_are_exact_and_validated():
    light = ThemeData.light()
    dark = ThemeData.dark()
    assert ThemeData() == light
    assert light.colors == ColorTokens(
        background=Color.hex("#FFFFFF"),
        surface=Color.hex("#F5F5F5"),
        surface_hover=Color.hex("#EAEAEA"),
        surface_pressed=Color.hex("#DCDCDC"),
        surface_disabled=Color.hex("#F0F0F0"),
        text=Color.hex("#1A1A1A"),
        text_muted=Color.hex("#666666"),
        border=Color.hex("#D0D0D0"),
        primary=Color.hex("#2563EB"),
        on_primary=Color.hex("#FFFFFF"),
    )
    assert dark.colors == ColorTokens(
        background=Color.hex("#121212"),
        surface=Color.hex("#1E1E1E"),
        surface_hover=Color.hex("#2A2A2A"),
        surface_pressed=Color.hex("#353535"),
        surface_disabled=Color.hex("#242424"),
        text=Color.hex("#F2F2F2"),
        text_muted=Color.hex("#A0A0A0"),
        border=Color.hex("#3A3A3A"),
        primary=Color.hex("#60A5FA"),
        on_primary=Color.hex("#0B1220"),
    )
    assert light.typography == TypographyTokens(
        body=Typography("Inter", 14.0, 400, False, 1.4, 0.0),
        title=Typography("Inter", 20.0, 600, False, 1.25, 0.0),
        label=Typography("Inter", 14.0, 600, False, 1.25, 0.0),
        caption=Typography("Inter", 12.0, 400, False, 1.33, 0.0),
    )
    assert dark.typography == light.typography
    assert light.spacing == SpacingTokens(
        xs=4.0,
        sm=8.0,
        md=12.0,
        lg=16.0,
        xl=24.0,
    )

    new_colors = dark.colors.copy(primary=Color.hex("#123456"))
    assert new_colors.primary == Color.hex("#123456")
    assert dark.colors.primary == Color.hex("#60A5FA")
    assert new_colors.text == dark.colors.text
    new_typography = light.typography.copy(title=Typography("Inter", 24.0))
    assert new_typography.title.size == 24.0
    assert light.typography.title.size == 20.0
    new_spacing = light.spacing.copy(xl=32.0)
    assert new_spacing.xl == 32.0
    assert light.spacing.xl == 24.0

    custom = light.copy(colors=dark.colors, spacing=new_spacing)
    assert custom.colors == dark.colors
    assert custom.typography == light.typography
    assert custom.spacing == new_spacing
    assert light != custom
    assert custom.colors == dark.colors
    with pytest.raises(TypeError):
        light.copy(colors=None)
    with pytest.raises(TypeError):
        light.copy(unknown=1)
    with pytest.raises(TypeError):
        ColorTokens(text="black")
    with pytest.raises(TypeError):
        TypographyTokens(body="body")
    with pytest.raises(ValueError):
        SpacingTokens(xs=-1.0)
    with pytest.raises(TypeError):
        ThemeData(colors="colors")
    with pytest.raises(TypeError):
        light.colors.copy(unknown=1)
    for group in (light.colors, light.typography, light.spacing, light):
        assert hasattr(type(group), "__slots__")


def test_theme_outside_composition_raises_and_widgets_capture_light_defaults():
    with pytest.raises(RuntimeError):
        theme()

    outside = TextStyleLeaf(style=TextStyle(color=Color(1.0, 0.0, 0.0, 1.0)))
    style = outside.style
    assert isinstance(style, TextStyle)
    assert style.font == ThemeData.light().typography.body
    assert style.color == Color(1.0, 0.0, 0.0, 1.0)


def test_ambient_theme_accepts_signal_and_theme_shadows_a_subtree():
    seen = []
    theme_signal = Signal(ThemeData.light())

    class Reader(Composite):
        def compose(self, state):
            active = theme()
            seen.append(active)
            yield Box(style=SurfaceStyle(fill=active.colors.surface))

    dark = ThemeData.dark()
    harness = TestHarness(
        App(
            Box(
                Theme(theme=theme_signal, child=Reader()),
                Theme(theme=dark, child=Reader()),
            ),
            theme=ThemeData.light(),
        )
    )
    try:
        harness.turn()
        assert seen == [ThemeData.light(), dark]
        assert harness.last_display_list[0].color == ThemeData.light().colors.surface
        assert harness.last_display_list[1].color == dark.colors.surface

        theme_signal.set(dark)
        harness.turn()
        assert seen[-2:] == [dark, dark]
        assert harness.last_display_list[0].color == dark.colors.surface
    finally:
        harness.close()

    with pytest.raises(TypeError):
        App(Box(), theme="dark")
    with pytest.raises(TypeError):
        App(Box(), theme=Signal("dark"))
    with pytest.raises(TypeError):
        Theme(theme="dark")
    with pytest.raises(TypeError):
        Theme(theme=Signal("dark"))
    with pytest.raises(TypeError):
        Runtime(
            platform=FakePlatformBackend(),
            renderer=RecordingRendererBackend(),
            text_measurer=None,
            theme="dark",
        )
    with pytest.raises(TypeError):
        Runtime(
            platform=FakePlatformBackend(),
            renderer=RecordingRendererBackend(),
            text_measurer=None,
            theme=Signal("dark"),
        )


def test_theme_prop_change_recomposes_only_readers_without_layout():
    log = []
    signals = []

    class Reader(Composite):
        def compose(self, state):
            log.append("reader")
            yield Box(style=SurfaceStyle(fill=theme().colors.background))

    class Static(Composite):
        def compose(self, state):
            log.append("static")
            yield Box(style=SurfaceStyle(fill=Color(1.0, 0.0, 0.0, 1.0)))

    class Root(Composite):
        def create_state(self):
            state = State()
            state.dark = Signal(False)
            signals.append(state.dark)
            return state

        def compose(self, state):
            log.append("root")
            active = ThemeData.dark() if state.dark.value else ThemeData.light()
            yield Theme(theme=active, child=Box(Reader(), Static()))

    harness = TestHarness(App(Root()))
    try:
        harness.turn()
        assert log == ["root", "reader", "static"]
        before = harness.counters

        log.clear()
        signals[0].set(True)
        harness.turn()

        assert log == ["root", "reader"]
        after = harness.counters
        assert after.rebuilds == before.rebuilds + 2
        assert after.layout_passes == before.layout_passes
        assert after.paint_passes == before.paint_passes + 1
        assert harness.last_display_list[0].color == ThemeData.dark().colors.background
        assert harness.last_display_list[1].color == Color(1.0, 0.0, 0.0, 1.0)
    finally:
        harness.close()


def test_theme_signal_replacement_resubscribes_readers_and_provider_does_not_subscribe():
    log = []
    sources = []
    first = Signal(ThemeData.light())
    second = Signal(ThemeData.dark())

    class Reader(Composite):
        def compose(self, state):
            log.append("reader")
            yield Box(style=SurfaceStyle(fill=theme().colors.background))

    class SourceProvider(Composite):
        def create_state(self):
            state = State()
            state.source = Signal(first)
            sources.append(state.source)
            return state

        def compose(self, state):
            log.append("source_provider")
            yield Box(Theme(theme=state.source.value, child=Reader()))

    harness = TestHarness(App(SourceProvider()))
    try:
        harness.turn()
        assert log == ["source_provider", "reader"]
        assert harness.last_display_list[0].color == ThemeData.light().colors.background

        log.clear()
        sources[0].set(second)
        harness.turn()
        assert log == ["source_provider", "reader"]
        assert harness.last_display_list[0].color == ThemeData.dark().colors.background

        log.clear()
        first.set(ThemeData.light().copy(colors=ThemeData.dark().colors))
        harness.turn()
        assert log == []

        log.clear()
        changed = ThemeData.dark().copy(
            colors=ThemeData.dark().colors.copy(background=Color.hex("#010203"))
        )
        second.set(changed)
        harness.turn()
        assert log == ["reader"]
        assert harness.last_display_list[0].color == Color.hex("#010203")
    finally:
        harness.close()

    provider_log = []
    theme_signal = Signal(ThemeData.light())

    class NonSubscribingProvider(Composite):
        def compose(self, state):
            provider_log.append("provider")
            yield Box(Theme(theme=theme_signal, child=LoggingReader()))

    class LoggingReader(Composite):
        def compose(self, state):
            provider_log.append("reader")
            yield Box(style=SurfaceStyle(fill=theme().colors.background))

    provider_harness = TestHarness(App(NonSubscribingProvider(), theme=ThemeData.light()))
    try:
        provider_harness.turn()
        assert provider_log == ["provider", "reader"]
        provider_log.clear()
        theme_signal.set(ThemeData.dark())
        provider_harness.turn()
        assert provider_log == ["reader"]
        assert provider_harness.last_display_list[0].color == ThemeData.dark().colors.background
    finally:
        provider_harness.close()


def test_theme_swap_recomposes_only_readers_and_color_change_is_paint_only():
    log = []

    class Reader(Composite):
        def compose(self, state):
            log.append("reader")
            yield Box(style=SurfaceStyle(fill=theme().colors.background))

    class Static(Composite):
        def compose(self, state):
            log.append("static")
            yield Box(style=SurfaceStyle(fill=Color(1.0, 0.0, 0.0, 1.0)))

    theme_signal = Signal(ThemeData.light())
    harness = TestHarness(App(Box(Reader(), Static()), theme=theme_signal))
    try:
        assert log == ["reader", "static"]
        harness.turn()
        before = harness.counters
        assert before.layout_passes == 1
        assert before.paint_passes == 1

        log.clear()
        theme_signal.set(ThemeData.dark())
        harness.turn()

        assert log == ["reader"]
        after = harness.counters
        assert after.rebuilds == before.rebuilds + 1
        assert after.layout_passes == before.layout_passes
        assert after.paint_passes == before.paint_passes + 1
        assert harness.last_display_list[0].color == ThemeData.dark().colors.background
        assert harness.last_display_list[1].color == Color(1.0, 0.0, 0.0, 1.0)
    finally:
        harness.close()


def test_text_style_omissions_resolve_from_theme_in_composition_and_explicit_wins():
    log = []

    class TextReader(Composite):
        def compose(self, state):
            log.append("text")
            yield TextStyleLeaf(style=TextStyle(color=Color(1.0, 0.0, 0.0, 1.0)))

    theme_signal = Signal(ThemeData.light())
    harness = TestHarness(App(TextReader(), theme=theme_signal))
    try:
        harness.turn()
        node = harness.node_tree.children[0]
        style = node.widget.style
        assert isinstance(style, TextStyle)
        assert style.font == ThemeData.light().typography.body
        assert style.color == Color(1.0, 0.0, 0.0, 1.0)
        assert log == ["text"]

        lifted = ThemeData.light().copy(
            typography=ThemeData.light().typography.copy(
                body=Typography("Inter", 20.0, 500, False, 1.2, 0.5)
            )
        )
        theme_signal.set(lifted)
        harness.turn()
        node = harness.node_tree.children[0]
        assert isinstance(node.widget.style, TextStyle)
        assert node.widget.style.font == lifted.typography.body
        assert node.widget.style.color == Color(1.0, 0.0, 0.0, 1.0)
        assert log == ["text", "text"]

        explicit = Typography("Mono", 18.0)
        explicit_node = TextStyleLeaf(style=TextStyle(font=explicit))
        resolved = explicit_node.style
        assert isinstance(resolved, TextStyle)
        assert resolved.font == explicit
        assert resolved.color == ThemeData.light().colors.text
    finally:
        harness.close()


def test_theme_typography_default_change_relayouts_and_paints_color_only_reader():
    color_reader_log = []
    text_reader_log = []

    class ColorReader(Composite):
        def compose(self, state):
            color_reader_log.append("color")
            yield Box(style=SurfaceStyle(fill=theme().colors.background))

    class TextReader(Composite):
        def compose(self, state):
            text_reader_log.append("text")
            yield TextStyleLeaf(style=TextStyle(color=theme().colors.text))

    theme_signal = Signal(ThemeData.light())
    harness = TestHarness(App(Box(ColorReader(), TextReader()), theme=theme_signal))
    try:
        harness.turn()
        before = harness.counters
        assert harness.node_tree.children[1].size.width == 14.0

        color_only = ThemeData.light().copy(
            colors=ThemeData.light().colors.copy(text=Color.hex("#111111"))
        )
        theme_signal.set(color_only)
        harness.turn()
        after_color = harness.counters
        assert color_reader_log[-1] == "color"
        assert after_color.layout_passes == before.layout_passes
        assert after_color.paint_passes == before.paint_passes + 1

        before_typography = after_color
        typography_changed = ThemeData.light().copy(
            colors=color_only.colors,
            typography=ThemeData.light().typography.copy(body=Typography("Inter", 22.0)),
        )
        theme_signal.set(typography_changed)
        harness.turn()
        after_typography = harness.counters
        assert after_typography.layout_passes == before_typography.layout_passes + 1
        assert after_typography.paint_passes == before_typography.paint_passes + 1
        assert harness.node_tree.children[1].size.width == 22.0
    finally:
        harness.close()


def test_text_style_patch_none_resets_to_active_theme_defaults():
    custom_font = Typography("Mono", 30.0)
    custom_color = Color(1.0, 0.0, 0.0, 1.0)
    resolved_holder = []

    class VariantReader(Composite):
        def compose(self, state):
            base = TextStyle(font=custom_font, color=custom_color)
            resolved = resolve_style(
                base,
                InteractionState(hovered=True, disabled=True),
                hover=TextStylePatch(font=Typography("Sans", 11.0)),
                disabled=TextStylePatch(font=None, color=None),
            )
            resolved_holder.append((base, resolved))
            yield TextStyleLeaf(style=resolved)

    dark = ThemeData.dark()
    harness = TestHarness(App(VariantReader(), theme=dark))
    try:
        harness.turn()
        base, resolved = resolved_holder[-1]
        assert base == TextStyle(font=custom_font, color=custom_color)
        assert resolved.font == dark.typography.body
        assert resolved.color == dark.colors.text
        assert isinstance(harness.node_tree.children[0].widget.style, TextStyle)
        assert harness.node_tree.children[0].widget.style == resolved

        plain = resolve_style(
            TextStyle(font=custom_font, color=custom_color),
            InteractionState(pressed=True),
            pressed=TextStylePatch(color=Color(0.0, 0.0, 1.0, 1.0)),
        )
        assert plain.font == custom_font
        assert plain.color == Color(0.0, 0.0, 1.0, 1.0)
        with pytest.raises(TypeError):
            resolve_style(
                TextStyle(font=custom_font, color=custom_color),
                InteractionState(hovered=True),
                hover=SurfaceStylePatch(),
            )
    finally:
        harness.close()


def test_box_paints_shadow_fill_and_inside_border_with_clamped_radius():
    shadow = Shadow(Offset(2.0, 4.0), 6.0, Color(0.0, 0.0, 0.0, 0.5))
    border = Border(3.0, Color(0.0, 0.0, 0.0, 1.0))
    fill = Color(1.0, 0.0, 0.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                Box(),
                style=SurfaceStyle(
                    fill=fill,
                    border=border,
                    radius=500.0,
                    shadow=shadow,
                ),
            ),
            width=100,
            height=40,
        )
    )
    try:
        harness.turn()
        commands = harness.last_display_list
        assert commands is not None
        assert len(commands) == 3
        rect = commands[0].rect
        assert rect == commands[1].rect == commands[2].rect
        assert (rect.x, rect.y, rect.width, rect.height) == (0.0, 0.0, 100.0, 40.0)
        assert isinstance(commands[0], DropShadow)
        assert isinstance(commands[1], Fill)
        assert isinstance(commands[2], UniformBorder)
        assert commands[0].radius == commands[1].radius == commands[2].radius == 20.0
        assert commands[0].offset == Offset(2.0, 4.0)
        assert commands[0].blur == 6.0
        assert commands[0].color == shadow.color
        assert commands[1].color == fill
        assert commands[2].width == 3.0
        assert commands[2].color == border.color
        assert harness.renderer.last_display_list == commands
    finally:
        harness.close()


def test_box_transparent_and_omitted_styles_paint_nothing():
    transparent = Color(0.0, 0.0, 0.0, 0.0)
    harness = TestHarness(
        App(
            Box(
                Box(
                    style=SurfaceStyle(
                        fill=transparent,
                        border=Border(2.0, transparent),
                        radius=5.0,
                        shadow=Shadow(Offset(), 2.0, transparent),
                    )
                ),
                Box(),
            )
        )
    )
    try:
        harness.turn()
        assert harness.last_display_list == ()
    finally:
        harness.close()
