"""Public-seam tests for widget spec reconciliation and invalidation scopes."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from quippy import (
    App,
    Box,
    Color,
    Composite,
    Leaf,
    Semantics,
    SemanticsRole,
    Signal,
    State,
    Style,
    SurfaceStyle,
)
from quippy.geometry import Size
from quippy.testing import TestHarness

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0

    def measure(self, ctx):
        return Size(self.width, self.height)


@dataclass(frozen=True, slots=True)
class MetricStyle(Style):
    size: float = 1.0
    color: str = "red"

    def measure_projection(self):
        return (self.size,)


@dataclass(frozen=True, slots=True)
class MetricLeaf(Leaf):
    def measure(self, ctx):
        style = self.style
        assert isinstance(style, MetricStyle)
        return Size(style.size, style.size)


def test_layout_prop_change_marks_layout_and_paint():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(10.0)
            signals.append(state.width)
            return state

        def compose(self, state):
            yield Box(FixedLeaf(width=state.width.value, height=20.0))

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters
        assert before.layout_passes == 1
        assert before.paint_passes == 1
        assert before.frames == 1

        signals[0].set(30.0)
        harness.turn()

        after = harness.counters
        assert after.layout_passes == before.layout_passes + 1
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        assert harness.node_tree.children[0].children[0].size == Size(30.0, 20.0)
    finally:
        harness.close()


def test_modifier_change_marks_layout_and_paint():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.modifiers = Signal(())
            signals.append(state.modifiers)
            return state

        def compose(self, state):
            yield Box(modifiers=state.modifiers.value)

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters

        signals[0].set(("opacity",))
        harness.turn()

        after = harness.counters
        assert after.layout_passes == before.layout_passes + 1
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        assert harness.node_tree.children[0].widget.modifiers == ("opacity",)
    finally:
        harness.close()


def test_style_projection_change_relayouts_while_color_change_repaints_only():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.style = Signal(MetricStyle(size=1.0, color="red"))
            signals.append(state.style)
            return state

        def compose(self, state):
            yield MetricLeaf(style=state.style.value)

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters
        assert before.layout_passes == 1
        assert before.paint_passes == 1
        assert before.frames == 1
        assert harness.node_tree.children[0].size == Size(1.0, 1.0)

        signals[0].set(MetricStyle(size=1.0, color="blue"))
        harness.turn()

        paint_only = harness.counters
        assert paint_only.layout_passes == before.layout_passes
        assert paint_only.measure_calls == before.measure_calls
        assert paint_only.paint_passes == before.paint_passes + 1
        assert paint_only.frames == before.frames + 1
        assert harness.node_tree.children[0].widget.style == MetricStyle(size=1.0, color="blue")

        signals[0].set(MetricStyle(size=2.0, color="blue"))
        harness.turn()

        relayout = harness.counters
        assert relayout.layout_passes == paint_only.layout_passes + 1
        assert relayout.paint_passes == paint_only.paint_passes + 1
        assert relayout.frames == paint_only.frames + 1
        assert harness.node_tree.children[0].size == Size(2.0, 2.0)
    finally:
        harness.close()


def test_surface_fill_change_repaints_without_layout_and_updates_display_list():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.fill = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.fill)
            return state

        def compose(self, state):
            yield Box(style=SurfaceStyle(fill=state.fill.value))

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters
        assert harness.last_display_list[0].color == Color(1.0, 0.0, 0.0, 1.0)

        green = Color(0.0, 1.0, 0.0, 1.0)
        signals[0].set(green)
        harness.turn()

        after = harness.counters
        assert after.layout_passes == before.layout_passes
        assert after.measure_calls == before.measure_calls
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        assert harness.last_display_list[0].color == green
        assert harness.renderer.last_display_list[0].color == green
    finally:
        harness.close()


def test_semantics_change_marks_semantics_and_paint_never_layout():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.semantics = Signal(Semantics(role=SemanticsRole.BUTTON, label="Off"))
            signals.append(state.semantics)
            return state

        def compose(self, state):
            yield Box(semantics=state.semantics.value)

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters
        assert harness.semantics_tree.root.children[0].label == "Off"

        signals[0].set(Semantics(role=SemanticsRole.BUTTON, label="On"))
        harness.turn()

        after = harness.counters
        assert after.layout_passes == before.layout_passes
        assert after.measure_calls == before.measure_calls
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        node = harness.semantics_tree.root.children[0]
        assert node.label == "On"
        assert node.role is SemanticsRole.BUTTON
    finally:
        harness.close()


def test_behavior_and_hit_slop_changes_mark_dispatch_only():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.behaviors = Signal(("a",))
            state.hit_slop = Signal(0.0)
            signals.extend([state.behaviors, state.hit_slop])
            return state

        def compose(self, state):
            yield Box(
                behaviors=state.behaviors.value,
                hit_slop=state.hit_slop.value,
            )

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters

        signals[0].set(("b",))
        harness.turn()

        behavior_after = harness.counters
        assert behavior_after.layout_passes == before.layout_passes
        assert behavior_after.paint_passes == before.paint_passes
        assert behavior_after.frames == before.frames
        assert harness.node_tree.children[0].widget.behaviors == ("b",)
        assert harness.node_tree.children[0].widget.hit_slop == 0.0

        signals[1].set(4.0)
        harness.turn()

        hit_slop_after = harness.counters
        assert hit_slop_after.layout_passes == before.layout_passes
        assert hit_slop_after.paint_passes == before.paint_passes
        assert hit_slop_after.frames == before.frames
        assert harness.node_tree.children[0].widget.behaviors == ("b",)
        assert harness.node_tree.children[0].widget.hit_slop == 4.0
    finally:
        harness.close()


def test_same_type_composite_prop_and_base_fields_are_distinct():
    signals = []
    child_builds = []
    child_updates = []

    @dataclass(frozen=True, slots=True)
    class Child(Composite):
        label: str = "a"

        def compose(self, state):
            child_builds.append(self.label)
            color = Color(1.0, 0.0, 0.0, 1.0) if self.label == "a" else Color(0.0, 1.0, 0.0, 1.0)
            yield Box(style=SurfaceStyle(fill=color))

        def on_update(self, prev):
            child_updates.append((prev.label, self.label))

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            state.behaviors = Signal(("a",))
            signals.extend([state.label, state.behaviors])
            return state

        def compose(self, state):
            yield Child(label=state.label.value, behaviors=state.behaviors.value)

    harness = TestHarness(App(Parent()))

    try:
        harness.turn()
        assert child_builds == ["a"]
        assert child_updates == []

        before_prop = harness.counters
        signals[0].set("b")
        harness.turn()

        prop_after = harness.counters
        assert child_updates == [("a", "b")]
        assert child_builds == ["a", "b"]
        assert prop_after.layout_passes == before_prop.layout_passes
        assert prop_after.paint_passes == before_prop.paint_passes + 1
        assert prop_after.frames == before_prop.frames + 1
        assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)
        assert harness.node_tree.children[0].widget.label == "b"

        before_base = harness.counters
        signals[1].set(("b",))
        harness.turn()

        base_after = harness.counters
        assert child_updates == [("a", "b")]
        assert child_builds == ["a", "b"]
        assert base_after.layout_passes == before_base.layout_passes
        assert base_after.paint_passes == before_base.paint_passes
        assert base_after.frames == before_base.frames
        assert harness.node_tree.children[0].widget.behaviors == ("b",)
    finally:
        harness.close()


def test_layout_reconciliation_excludes_children_from_spec_comparison():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.fill = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.fill)
            return state

        def compose(self, state):
            yield Box(Box(style=SurfaceStyle(fill=state.fill.value)))

    harness = TestHarness(App(Root()))

    try:
        harness.turn()
        before = harness.counters

        green = Color(0.0, 1.0, 0.0, 1.0)
        signals[0].set(green)
        harness.turn()

        after = harness.counters
        assert after.layout_passes == before.layout_passes
        assert after.measure_calls == before.measure_calls
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        assert harness.last_display_list[0].color == green
    finally:
        harness.close()
