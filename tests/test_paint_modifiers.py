"""Public-seam tests for paint modifiers, display-list flattening, and repaint boundaries."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass

import pytest

from quippy import App
from quippy.geometry import Alignment, EdgeInsets, Offset, Rect, Size
from quippy.reactive import Signal
from quippy.rendering import PaintState
from quippy.style import Color, SurfaceStyle
from quippy.testing import TestHarness
from quippy.widgets import (
    Box,
    Clip,
    Composite,
    Leaf,
    Modifier,
    Opacity,
    Padding,
    Positioned,
    RepaintBoundary,
    State,
    Transform,
)

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0
    fill: bool = False

    def measure(self, ctx):
        return Size(self.width, self.height)


def test_opacity_transform_and_clip_validate_inputs():
    assert Opacity(0.0).opacity == 0.0
    assert Opacity(1).opacity == 1.0
    for value in (-0.01, 1.01, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            Opacity(value)
    with pytest.raises(TypeError):
        Opacity("0.5")
    with pytest.raises(TypeError):
        Opacity(True)

    transform = Transform(
        translation=Offset(1.0, 2.0),
        translation_fraction=Offset(0.5, -0.25),
        scale=(2.0, 3.0),
        origin=Alignment.top_left,
    )
    assert transform.translation == Offset(1.0, 2.0)
    assert transform.translation_fraction == Offset(0.5, -0.25)
    assert transform.scale == (2.0, 3.0)
    assert transform.origin == Alignment.top_left
    assert Transform().scale == (1.0, 1.0)
    assert Transform().origin == Alignment.center

    with pytest.raises(TypeError):
        Transform(translation=(1.0, 2.0))
    with pytest.raises(TypeError):
        Transform(scale=[1.0, 2.0])
    with pytest.raises(TypeError):
        Transform(scale=("1", 2.0))
    with pytest.raises(ValueError):
        Transform(scale=(0.0, 1.0))
    with pytest.raises(ValueError):
        Transform(scale=(1.0, -1.0))
    with pytest.raises(ValueError):
        Transform(scale=(float("nan"), 1.0))
    with pytest.raises(TypeError):
        Transform(origin=(0.0, 0.0))
    assert Clip() == Clip()
    assert RepaintBoundary() == RepaintBoundary()

    for modifier in (Opacity(0.5), transform, Clip(), RepaintBoundary()):
        with pytest.raises((AttributeError, TypeError, FrozenInstanceError)):
            modifier.extra = 1


def test_modifier_paint_state_hook_defaults_to_identity_and_runtime_delegates():
    state = PaintState(clip=Rect(1.0, 2.0, 3.0, 4.0), opacity=0.5, transform=(2.0, 3.0, 4.0, 5.0))
    rect = Rect(10.0, 20.0, 30.0, 40.0)
    assert Modifier()._apply_paint_state(state, rect) is state

    @dataclass(frozen=True, slots=True)
    class Tint(Modifier):
        def _apply_paint_state(self, inner, inner_rect):
            return inner.apply_opacity(0.25)

    assert Tint()._apply_paint_state(state, rect).opacity == pytest.approx(0.125)

    harness = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=Color(1.0, 0.0, 0.0, 1.0)),
                modifiers=(Tint(), Opacity(0.5)),
            ),
            width=50,
            height=50,
        )
    )
    try:
        harness.turn()
        assert harness.last_display_list[0].opacity == pytest.approx(0.125)
    finally:
        harness.close()


def test_paint_modifiers_are_pass_through_for_layout():
    @dataclass(frozen=True, slots=True)
    class LeafWithPaintModifiers(FixedLeaf):
        pass

    leaf = LeafWithPaintModifiers(
        width=10.0,
        height=20.0,
        modifiers=(
            Opacity(0.5),
            Transform(translation=Offset(50.0, 60.0), scale=(2.0, 2.0)),
            Clip(),
            RepaintBoundary(),
        ),
    )
    harness = TestHarness(App(Box(leaf), width=100, height=100))
    try:
        harness.turn()
        node = harness.node_tree.children[0]
        assert node.size == Size(10.0, 20.0)
        assert node.offset == Offset(0.0, 0.0)
    finally:
        harness.close()


def test_flattening_applies_opacity_transform_and_clip_in_chain_order():
    red = Color(1.0, 0.0, 0.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=red),
                modifiers=(
                    Opacity(0.5),
                    Transform(
                        translation=Offset(10.0, 20.0),
                        translation_fraction=Offset(0.5, 0.25),
                        scale=(2.0, 3.0),
                        origin=Alignment.top_left,
                    ),
                    Clip(),
                    Opacity(0.4),
                ),
            ),
            width=100,
            height=40,
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.rect == Rect(0.0, 0.0, 100.0, 40.0)
        assert command.opacity == pytest.approx(0.2)
        effective_offset = Offset(10.0 + 0.5 * 100.0, 20.0 + 0.25 * 40.0)
        assert effective_offset == Offset(60.0, 30.0)
        assert command.transform == (2.0, 3.0, 60.0, 30.0)
        assert command.clip == Rect(60.0, 30.0, 200.0, 120.0)
        assert harness.renderer.last_display_list == (command,)
        with pytest.raises(FrozenInstanceError):
            command.opacity = 0.5
    finally:
        harness.close()


def test_transform_origin_and_center_pivot_fold_into_translation():
    harness = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=Color(1.0, 0.0, 0.0, 1.0)),
                modifiers=(
                    Transform(
                        translation=Offset(5.0, -5.0),
                        translation_fraction=Offset(0.5, 0.25),
                        scale=(2.0, 4.0),
                        origin=Alignment.center,
                    ),
                ),
            ),
            width=200,
            height=100,
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.transform == (2.0, 4.0, 5.0, -130.0)
    finally:
        harness.close()


def test_nested_opacity_multiplies_each_primitive_without_group_isolation():
    red = Color(1.0, 0.0, 0.0, 1.0)
    blue = Color(0.0, 0.0, 1.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                Box(style=SurfaceStyle(fill=red)),
                Box(style=SurfaceStyle(fill=blue), modifiers=(Opacity(0.5),)),
                modifiers=(Opacity(0.5),),
            ),
            width=50,
            height=50,
        )
    )
    try:
        harness.turn()
        commands = harness.last_display_list
        assert len(commands) == 2
        assert [command.opacity for command in commands] == [0.5, 0.25]
        assert [command.color for command in commands] == [red, blue]
    finally:
        harness.close()


def test_child_transform_composes_with_outer_transform():
    red = Color(1.0, 0.0, 0.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                Box(
                    style=SurfaceStyle(fill=red),
                    modifiers=(
                        Positioned(left=20.0, top=10.0, width=5.0, height=5.0),
                        Transform(
                            translation=Offset(5.0, 0.0),
                            scale=(3.0, 1.0),
                            origin=Alignment.top_left,
                        ),
                    ),
                ),
                style=SurfaceStyle(),
                modifiers=(
                    Transform(
                        translation=Offset(10.0, 0.0),
                        scale=(2.0, 2.0),
                        origin=Alignment.top_left,
                    ),
                ),
            ),
            width=200,
            height=100,
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.rect == Rect(20.0, 10.0, 5.0, 5.0)
        assert command.transform == (6.0, 2.0, -60.0, 0.0)
    finally:
        harness.close()


def test_clip_and_transform_compose_in_modifier_chain_order_and_intersect_clips():
    red = Color(1.0, 0.0, 0.0, 1.0)
    clip_outer = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=red),
                modifiers=(Clip(), Transform(translation=Offset(10.0, 0.0))),
            ),
            width=100,
            height=100,
        )
    )
    try:
        clip_outer.turn()
        command = clip_outer.last_display_list[0]
        assert command.clip == Rect(0.0, 0.0, 100.0, 100.0)
        assert command.transform == (1.0, 1.0, 10.0, 0.0)
    finally:
        clip_outer.close()

    transform_outer = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=red),
                modifiers=(
                    Transform(
                        translation=Offset(10.0, 0.0),
                        scale=(2.0, 2.0),
                        origin=Alignment.top_left,
                    ),
                    Clip(),
                ),
            ),
            width=100,
            height=100,
        )
    )
    try:
        transform_outer.turn()
        command = transform_outer.last_display_list[0]
        assert command.clip == Rect(10.0, 0.0, 200.0, 200.0)
        assert command.transform == (2.0, 2.0, 10.0, 0.0)
    finally:
        transform_outer.close()

    intersecting = TestHarness(
        App(
            Box(
                Box(
                    style=SurfaceStyle(fill=red),
                    modifiers=(
                        Positioned(left=50.0, top=10.0, width=100.0, height=50.0),
                        Clip(),
                    ),
                ),
                style=SurfaceStyle(),
                modifiers=(Clip(),),
            ),
            width=100,
            height=100,
        )
    )
    try:
        intersecting.turn()
        command = intersecting.last_display_list[0]
        assert command.clip == Rect(50.0, 10.0, 50.0, 50.0)
    finally:
        intersecting.close()


def test_modifier_invalidation_scopes_paint_hit_and_layout():
    signals = {}

    class Root(Composite):
        def create_state(self):
            state = State()
            state.opacity = Signal(0.5)
            state.translation = Signal(0.0)
            state.clipped = Signal(False)
            state.padding = Signal(0.0)
            signals.update(
                opacity=state.opacity,
                translation=state.translation,
                clipped=state.clipped,
                padding=state.padding,
            )
            return state

        def compose(self, state):
            modifiers = [
                Opacity(state.opacity.value),
                Transform(translation=Offset(state.translation.value, 0.0)),
            ]
            if state.clipped.value:
                modifiers.append(Clip())
            padding = state.padding.value
            if padding:
                modifiers.append(Padding(EdgeInsets(padding, padding, padding, padding)))
            yield Box(
                style=SurfaceStyle(fill=Color(1.0, 0.0, 0.0, 1.0)),
                modifiers=tuple(modifiers),
            )

    harness = TestHarness(App(Root(), width=100, height=80))
    try:
        harness.turn()
        before = harness.counters
        assert before.layout_passes == 1
        assert before.paint_passes == 1
        assert harness.last_display_list[0].opacity == 0.5

        signals["opacity"].set(0.25)
        harness.turn()
        opacity_after = harness.counters
        assert opacity_after.layout_passes == before.layout_passes
        assert opacity_after.paint_passes == before.paint_passes + 1
        assert opacity_after.frames == before.frames + 1
        assert harness.last_display_list[0].opacity == 0.25

        signals["translation"].set(12.0)
        harness.turn()
        transform_after = harness.counters
        assert transform_after.layout_passes == opacity_after.layout_passes
        assert transform_after.paint_passes == opacity_after.paint_passes + 1
        assert harness.last_display_list[0].transform == (1.0, 1.0, 12.0, 0.0)

        signals["clipped"].set(True)
        harness.turn()
        clip_after = harness.counters
        assert clip_after.layout_passes == transform_after.layout_passes
        assert clip_after.paint_passes == transform_after.paint_passes + 1
        assert harness.last_display_list[0].clip == Rect(12.0, 0.0, 100.0, 80.0)

        signals["padding"].set(4.0)
        harness.turn()
        layout_after = harness.counters
        assert layout_after.layout_passes == clip_after.layout_passes + 1
        assert layout_after.paint_passes == clip_after.paint_passes + 1
    finally:
        harness.close()


def test_repaint_boundary_caches_reuses_and_flattens_full_frame():
    signals = []

    class ColorBox(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            yield Box(
                Box(
                    Box(style=SurfaceStyle(fill=state.color.value)),
                )
            )

    harness = TestHarness(
        App(
            Box(
                Box(ColorBox(), modifiers=(RepaintBoundary(),)),
                Box(ColorBox(), modifiers=(RepaintBoundary(),)),
            ),
            width=100,
            height=80,
        )
    )
    try:
        harness.turn()
        first = harness.counters
        assert first.repaint_boundary_rebuilds == 2
        assert first.repaint_boundary_reuses == 0
        first_commands = harness.last_display_list
        assert len(first_commands) == 2
        assert first_commands[0].color == Color(1.0, 0.0, 0.0, 1.0)
        assert first_commands[1].color == Color(1.0, 0.0, 0.0, 1.0)

        green = Color(0.0, 1.0, 0.0, 1.0)
        signals[0].set(green)
        harness.turn()
        second = harness.counters
        assert second.repaint_boundary_reuses == 1
        assert second.repaint_boundary_rebuilds == 3
        assert first.paint_nodes == 11
        assert second.paint_nodes - first.paint_nodes == 7
        assert second.frames == first.frames + 1
        assert second.presents == first.presents + 1
        second_commands = harness.last_display_list
        assert len(second_commands) == 2
        assert second_commands[0].color == green
        assert second_commands[1] is first_commands[1]
        assert harness.renderer.last_display_list == second_commands

        blue = Color(0.0, 0.0, 1.0, 1.0)
        signals[1].set(blue)
        harness.turn()
        third = harness.counters
        assert third.repaint_boundary_reuses == 2
        assert third.repaint_boundary_rebuilds == 4
        assert third.paint_nodes - second.paint_nodes == 7
        assert third.frames == second.frames + 1
        assert third.presents == second.presents + 1
        third_commands = harness.last_display_list
        assert len(third_commands) == 2
        assert third_commands[0] is second_commands[0]
        assert third_commands[1].color == blue

        idle = harness.counters
        harness.turn()
        assert harness.counters.paint_passes == idle.paint_passes
        assert harness.counters.frames == idle.frames
    finally:
        harness.close()


def test_repaint_boundary_fragment_flattens_outer_and_inner_transforms_at_offset():
    red = Color(1.0, 0.0, 0.0, 1.0)
    green = Color(0.0, 1.0, 0.0, 1.0)
    signals = []

    class ColorBox(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(red)
            signals.append(state.color)
            return state

        def compose(self, state):
            yield Box(
                style=SurfaceStyle(fill=state.color.value),
                modifiers=(
                    Transform(
                        translation=Offset(5.0, 0.0),
                        scale=(2.0, 2.0),
                        origin=Alignment.top_left,
                    ),
                    Opacity(0.5),
                    RepaintBoundary(),
                    Transform(
                        translation=Offset(0.0, 3.0),
                        origin=Alignment.top_left,
                    ),
                ),
            )

    harness = TestHarness(
        App(
            Box(ColorBox(modifiers=(Positioned(left=20.0, top=10.0, width=30.0, height=20.0),))),
            width=200,
            height=100,
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.rect == Rect(20.0, 10.0, 30.0, 20.0)
        assert command.transform == (2.0, 2.0, -15.0, -4.0)
        assert command.opacity == 0.5

        signals[0].set(green)
        harness.turn()
        rebuilt = harness.last_display_list[0]
        assert rebuilt.color == green
        assert rebuilt.rect == command.rect
        assert rebuilt.transform == command.transform
        assert rebuilt.opacity == 0.5
        assert harness.counters.repaint_boundary_rebuilds == 2
        assert harness.counters.repaint_boundary_reuses == 0
    finally:
        harness.close()


def test_opacity_product_includes_style_color_alpha():
    red = Color(1.0, 0.0, 0.0, 0.5)
    harness = TestHarness(
        App(
            Box(
                style=SurfaceStyle(fill=red),
                modifiers=(Opacity(0.5),),
            ),
            width=50,
            height=50,
        )
    )
    try:
        harness.turn()
        command = harness.last_display_list[0]
        assert command.opacity == 0.25
        assert command.color == red
    finally:
        harness.close()


def test_nested_repaint_boundary_stops_paint_dirty_propagation_and_reuses_outer():
    signals = []

    class ColorBox(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            yield Box(style=SurfaceStyle(fill=state.color.value))

    blue = Color(0.0, 0.0, 1.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                Box(
                    Box(
                        ColorBox(),
                        modifiers=(RepaintBoundary(),),
                    ),
                    Box(style=SurfaceStyle(fill=blue)),
                    modifiers=(RepaintBoundary(),),
                )
            ),
            width=100,
            height=80,
        )
    )
    try:
        harness.turn()
        first = harness.counters
        assert first.repaint_boundary_rebuilds == 2
        assert first.repaint_boundary_reuses == 0
        first_commands = harness.last_display_list
        assert len(first_commands) == 2
        assert first_commands[0].color == Color(1.0, 0.0, 0.0, 1.0)
        assert first_commands[1].color == blue

        green = Color(0.0, 1.0, 0.0, 1.0)
        signals[0].set(green)
        harness.turn()
        second = harness.counters
        assert second.repaint_boundary_rebuilds == 3
        assert second.repaint_boundary_reuses == 1
        assert second.frames == first.frames + 1
        second_commands = harness.last_display_list
        assert len(second_commands) == 2
        assert second_commands[0].color == green
        assert second_commands[1] is first_commands[1]
        assert harness.renderer.last_display_list == second_commands
    finally:
        harness.close()
