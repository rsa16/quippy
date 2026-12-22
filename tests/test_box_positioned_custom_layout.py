"""Public-seam tests for Box overlay, Positioned, and CustomLayout."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from quippy import App
from quippy.geometry import Alignment, BoxConstraints, Direction, Offset, Rect, Size
from quippy.reactive import Signal
from quippy.rendering import Fill
from quippy.style import Color, SurfaceStyle
from quippy.testing import TestHarness
from quippy.widgets import (
    Box,
    Composite,
    CustomLayout,
    Directionality,
    LayoutError,
    Leaf,
    Positioned,
    Row,
    State,
)

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 0.0
    height: float = 0.0

    def measure(self, ctx):
        return ctx.constraints.constrain(Size(self.width, self.height))


@dataclass(frozen=True, slots=True)
class MeasureOnlyLayout(CustomLayout):
    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, ctx.constraints)
        ctx.place(child, Offset())
        return size


@dataclass(frozen=True, slots=True)
class ConstrainedParent(CustomLayout):
    constraints: BoxConstraints = field(default_factory=BoxConstraints)

    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, self.constraints)
        ctx.place(child, Offset())
        return size


def test_positioned_both_edges_measures_tight_and_places_at_edges():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(
                    width=500.0,
                    height=500.0,
                    modifiers=(Positioned(left=10.0, right=20.0, top=30.0, bottom=40.0),),
                )
            )
        )
    )
    harness.turn()

    child = harness.node_tree.children[0]
    assert child.size == Size(770.0, 530.0)
    assert child.offset == Offset(10.0, 30.0)


def test_box_with_only_positioned_children_sizes_to_constrained_zero():
    child = FixedLeaf(
        width=50.0,
        height=40.0,
        modifiers=(Positioned(left=5.0, top=6.0, width=50.0, height=40.0),),
    )

    loose = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.loose(300.0, 200.0),
                children=(Box(child),),
            )
        )
    )
    loose.turn()
    box = loose.node_tree.children[0]
    assert box.size == Size(0.0, 0.0)
    assert box.children[0].size == Size(50.0, 40.0)
    assert box.children[0].offset == Offset(5.0, 6.0)

    tight = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.tight(200.0, 100.0),
                children=(Box(child),),
            )
        )
    )
    tight.turn()
    assert tight.node_tree.children[0].size == Size(200.0, 100.0)

    minimum = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints(20.0, 300.0, 10.0, 200.0),
                children=(Box(child),),
            )
        )
    )
    minimum.turn()
    assert minimum.node_tree.children[0].size == Size(20.0, 10.0)


def test_positioned_one_edge_and_explicit_size_place_from_physical_edges():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(
                    width=999.0,
                    height=999.0,
                    modifiers=(Positioned(left=10.0, top=20.0, width=100.0, height=50.0),),
                ),
                FixedLeaf(
                    width=999.0,
                    height=999.0,
                    modifiers=(Positioned(right=30.0, bottom=40.0, width=100.0, height=50.0),),
                ),
            )
        )
    )
    harness.turn()

    children = harness.node_tree.children
    assert [child.size for child in children] == [Size(100.0, 50.0), Size(100.0, 50.0)]
    assert [child.offset for child in children] == [Offset(10.0, 20.0), Offset(670.0, 510.0)]


def test_positioned_start_end_map_through_direction_and_physical_edges_do_not_flip():
    harness = TestHarness(
        App(
            Directionality(
                direction=Direction.RTL,
                child=Box(
                    FixedLeaf(
                        width=999.0,
                        height=999.0,
                        modifiers=(Positioned(start=10.0, width=100.0, top=20.0, height=50.0),),
                    ),
                    FixedLeaf(
                        width=999.0,
                        height=999.0,
                        modifiers=(Positioned(end=30.0, width=100.0, bottom=40.0, height=50.0),),
                    ),
                    FixedLeaf(
                        width=999.0,
                        height=999.0,
                        modifiers=(Positioned(left=7.0, top=8.0, width=20.0, height=10.0),),
                    ),
                    FixedLeaf(
                        width=999.0,
                        height=999.0,
                        modifiers=(Positioned(start=10.0, end=20.0, top=0.0, bottom=0.0),),
                    ),
                ),
            )
        )
    )
    harness.turn()

    box = harness.node_tree.children[0]
    assert box.size == Size(800.0, 600.0)
    assert [child.size for child in box.children] == [
        Size(100.0, 50.0),
        Size(100.0, 50.0),
        Size(20.0, 10.0),
        Size(770.0, 600.0),
    ]
    assert [child.offset for child in box.children] == [
        Offset(690.0, 20.0),
        Offset(30.0, 510.0),
        Offset(7.0, 8.0),
        Offset(20.0, 0.0),
    ]


def test_positioned_rejects_mixed_physical_and_logical_edges_colliding_under_rtl():
    for marker in (
        Positioned(left=10.0, end=100.0, top=0.0, bottom=0.0),
        Positioned(right=30.0, start=90.0, top=0.0, bottom=0.0),
    ):
        harness = TestHarness(
            App(
                Directionality(
                    direction=Direction.RTL,
                    child=Box(
                        FixedLeaf(width=10.0, height=10.0, modifiers=(marker,)),
                    ),
                )
            )
        )
        with pytest.raises(LayoutError):
            harness.turn()


def test_positioned_one_edge_only_measures_loose_up_to_remaining_space():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(
                    width=1000.0,
                    height=1000.0,
                    modifiers=(Positioned(left=10.0, top=20.0),),
                ),
                FixedLeaf(
                    width=1000.0,
                    height=1000.0,
                    modifiers=(Positioned(right=30.0, bottom=40.0),),
                ),
                FixedLeaf(
                    width=1000.0,
                    height=1000.0,
                    modifiers=(Positioned(left=10.0, right=20.0, top=30.0),),
                ),
                FixedLeaf(
                    width=50.0,
                    height=40.0,
                    modifiers=(Positioned(right=30.0, bottom=40.0),),
                ),
            )
        )
    )
    harness.turn()

    children = harness.node_tree.children
    assert [child.size for child in children] == [
        Size(790.0, 580.0),
        Size(770.0, 560.0),
        Size(770.0, 570.0),
        Size(50.0, 40.0),
    ]
    assert [child.offset for child in children] == [
        Offset(10.0, 20.0),
        Offset(0.0, 0.0),
        Offset(10.0, 30.0),
        Offset(720.0, 520.0),
    ]


def test_positioned_missing_axis_measures_loose_up_to_box_max_and_aligns_at_start():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(
                    width=1000.0,
                    height=1000.0,
                    modifiers=(Positioned(top=10.0),),
                ),
                FixedLeaf(
                    width=1000.0,
                    height=1000.0,
                    modifiers=(Positioned(),),
                ),
                FixedLeaf(
                    width=100.0,
                    height=50.0,
                    modifiers=(Positioned(width=100.0, height=50.0),),
                ),
            )
        )
    )
    harness.turn()

    children = harness.node_tree.children
    assert [child.size for child in children] == [
        Size(800.0, 590.0),
        Size(800.0, 600.0),
        Size(100.0, 50.0),
    ]
    assert [child.offset for child in children] == [
        Offset(0.0, 10.0),
        Offset(0.0, 0.0),
        Offset(0.0, 0.0),
    ]


def test_positioned_children_do_not_contribute_to_box_sizing_and_overflow():
    harness = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.loose(300.0, 200.0),
                children=(
                    Box(
                        FixedLeaf(width=40.0, height=30.0),
                        FixedLeaf(width=20.0, height=10.0),
                        FixedLeaf(
                            width=250.0,
                            height=180.0,
                            modifiers=(Positioned(left=0.0, top=0.0, width=250.0, height=180.0),),
                        ),
                        alignment=Alignment.center,
                    ),
                ),
            )
        )
    )
    harness.turn()

    box = harness.node_tree.children[0]
    assert box.size == Size(40.0, 30.0)
    assert [child.size for child in box.children] == [
        Size(40.0, 30.0),
        Size(20.0, 10.0),
        Size(250.0, 180.0),
    ]
    assert [child.offset for child in box.children] == [
        Offset(0.0, 0.0),
        Offset(10.0, 10.0),
        Offset(0.0, 0.0),
    ]


def test_positioned_both_edges_clamp_when_edges_exceed_box_extent():
    harness = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.tight(50.0, 50.0),
                children=(
                    Box(
                        FixedLeaf(
                            width=20.0,
                            height=20.0,
                            modifiers=(
                                Positioned(
                                    left=40.0,
                                    right=40.0,
                                    top=40.0,
                                    bottom=40.0,
                                ),
                            ),
                        )
                    ),
                ),
            )
        )
    )
    harness.turn()

    child = harness.node_tree.children[0].children[0]
    assert child.size == Size(0.0, 0.0)
    assert child.offset == Offset(40.0, 40.0)


def test_positioned_overflow_is_not_clipped():
    color = Color(1.0, 0.0, 0.0, 1.0)
    harness = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.tight(200.0, 100.0),
                children=(
                    Box(
                        Box(
                            FixedLeaf(width=1.0, height=1.0),
                            style=SurfaceStyle(fill=color),
                            modifiers=(
                                Positioned(
                                    left=150.0,
                                    top=50.0,
                                    width=100.0,
                                    height=100.0,
                                ),
                            ),
                        )
                    ),
                ),
            )
        )
    )
    harness.turn()

    positioned = harness.node_tree.children[0].children[0]
    assert positioned.size == Size(100.0, 100.0)
    assert positioned.offset == Offset(150.0, 50.0)
    fills = [command for command in harness.current_display_list if isinstance(command, Fill)]
    assert [(fill.rect, fill.clip) for fill in fills] == [
        (Rect(150.0, 50.0, 100.0, 100.0), None),
    ]


def test_non_positioned_box_children_measure_loose_size_and_align_within_box():
    harness = TestHarness(
        App(
            ConstrainedParent(
                constraints=BoxConstraints.loose(100.0, 50.0),
                children=(
                    Box(
                        FixedLeaf(width=120.0, height=20.0),
                        FixedLeaf(width=30.0, height=80.0),
                        alignment=Alignment.center,
                    ),
                ),
            )
        )
    )
    harness.turn()

    box = harness.node_tree.children[0]
    assert box.size == Size(100.0, 50.0)
    assert [child.size for child in box.children] == [Size(100.0, 20.0), Size(30.0, 50.0)]
    assert [child.offset for child in box.children] == [Offset(0.0, 15.0), Offset(35.0, 0.0)]


def test_box_paints_children_in_order_with_last_child_on_top():
    red = Color(1.0, 0.0, 0.0, 1.0)
    green = Color(0.0, 1.0, 0.0, 1.0)
    harness = TestHarness(
        App(
            Box(
                Box(FixedLeaf(width=10.0, height=10.0), style=SurfaceStyle(fill=red)),
                Box(FixedLeaf(width=10.0, height=10.0), style=SurfaceStyle(fill=green)),
            )
        )
    )
    harness.turn()

    fills = [command for command in harness.current_display_list if isinstance(command, Fill)]
    assert [(fill.color, fill.rect) for fill in fills] == [
        (red, Rect(0.0, 0.0, 10.0, 10.0)),
        (green, Rect(0.0, 0.0, 10.0, 10.0)),
    ]


def test_reactive_positioned_change_relayouts_tight_child_parent():
    signals: list[Signal[float]] = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.left = Signal(10.0)
            signals.append(state.left)
            return state

        def compose(self, state):
            yield Box(
                FixedLeaf(
                    width=500.0,
                    height=500.0,
                    modifiers=(
                        Positioned(
                            left=state.left.value,
                            right=20.0,
                            top=30.0,
                            bottom=40.0,
                        ),
                    ),
                )
            )

    harness = TestHarness(App(Root()))
    harness.turn()

    child = harness.node_tree.children[0].children[0]
    assert child.size == Size(770.0, 530.0)
    assert child.offset == Offset(10.0, 30.0)

    signals[0].set(50.0)
    harness.turn()

    child = harness.node_tree.children[0].children[0]
    assert child.size == Size(730.0, 530.0)
    assert child.offset == Offset(50.0, 30.0)


def test_custom_layout_enforces_measure_and_place_accounting():
    def assert_layout_error(widget, expected):
        harness = TestHarness(App(widget))
        with pytest.raises(LayoutError, match=expected):
            harness.turn()

    class LeavesUnmeasured(CustomLayout):
        def measure_policy(self, ctx):
            return Size()

    class LeavesUnplaced(CustomLayout):
        def measure_policy(self, ctx):
            ctx.measure(ctx.children[0], BoxConstraints())
            return Size()

    class MeasuresTwice(CustomLayout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            ctx.measure(child, BoxConstraints())
            ctx.measure(child, BoxConstraints())
            return Size()

    class MeasuresOutsider(CustomLayout):
        def measure_policy(self, ctx):
            ctx.measure(FixedLeaf(width=1.0, height=1.0), BoxConstraints())
            return Size()

    class PlacesBeforeMeasure(CustomLayout):
        def measure_policy(self, ctx):
            ctx.place(ctx.children[0], Offset())
            return Size()

    class PlacesTwice(CustomLayout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            ctx.measure(child, BoxConstraints())
            ctx.place(child, Offset())
            ctx.place(child, Offset())
            return Size()

    child = FixedLeaf(width=1.0, height=1.0)
    assert_layout_error(LeavesUnmeasured(children=(child,)), "Layout left a child unmeasured")
    assert_layout_error(LeavesUnplaced(children=(child,)), "Layout left a child unplaced")
    assert_layout_error(
        MeasuresTwice(children=(child,)),
        "child measured more than once in one layout pass",
    )
    assert_layout_error(MeasuresOutsider(), "measure called for a non-child node")
    assert_layout_error(PlacesBeforeMeasure(children=(child,)), "place called before measure")
    assert_layout_error(
        PlacesTwice(children=(child,)),
        "child placed more than once in one layout pass",
    )


def test_custom_layout_forbids_signal_reads_and_writes():
    signal = Signal(1.0)

    class ReadsSignal(CustomLayout):
        def measure_policy(self, ctx):
            _ = signal.value
            return Size()

    class WritesSignal(CustomLayout):
        def measure_policy(self, ctx):
            signal.set(2.0)
            return Size()

    with pytest.raises(RuntimeError):
        TestHarness(App(ReadsSignal())).turn()
    with pytest.raises(RuntimeError):
        TestHarness(App(WritesSignal())).turn()


def test_custom_layout_intrinsics_default_to_last_measured_size_and_can_be_overridden():
    records = []

    @dataclass(frozen=True, slots=True)
    class IntrinsicProbe(CustomLayout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            before = (
                ctx.min_intrinsic_width(child),
                ctx.max_intrinsic_width(child),
                ctx.min_intrinsic_height(child),
                ctx.max_intrinsic_height(child),
            )
            size = ctx.measure(
                child,
                BoxConstraints.loose(ctx.constraints.max_width, ctx.constraints.max_height),
            )
            after = (
                ctx.min_intrinsic_width(child),
                ctx.max_intrinsic_width(child),
                ctx.min_intrinsic_height(child),
                ctx.max_intrinsic_height(child),
            )
            records.append((before, after))
            ctx.place(child, Offset())
            return ctx.constraints.constrain(size)

    @dataclass(frozen=True, slots=True)
    class ClampedCustom(CustomLayout):
        def measure_policy(self, ctx):
            return ctx.constraints.constrain(Size(100.0, 100.0))

    harness = TestHarness(App(IntrinsicProbe(children=(ClampedCustom(),))))
    harness.turn()
    assert records[-1] == (
        (0.0, 0.0, 0.0, 0.0),
        (100.0, 100.0, 100.0, 100.0),
    )

    harness.resize(50.0, 40.0)
    harness.turn()
    assert records[-1] == (
        (100.0, 100.0, 100.0, 100.0),
        (50.0, 50.0, 40.0, 40.0),
    )

    @dataclass(frozen=True, slots=True)
    class OverriddenCustom(CustomLayout):
        def measure_policy(self, ctx):
            return Size(12.0, 34.0)

        def min_intrinsic_width(self, height, ctx):
            return 1.0

        def max_intrinsic_width(self, height, ctx):
            return 2.0

        def min_intrinsic_height(self, width, ctx):
            return 3.0

        def max_intrinsic_height(self, width, ctx):
            return 4.0

    records.clear()
    overridden = TestHarness(App(IntrinsicProbe(children=(OverriddenCustom(),))))
    overridden.turn()
    assert records[-1][1] == (1.0, 2.0, 3.0, 4.0)


def test_positioned_is_rejected_outside_direct_box_parent_or_duplicated():
    positioned_leaf = FixedLeaf(
        width=10.0,
        height=10.0,
        modifiers=(Positioned(left=1.0),),
    )

    misplaced = TestHarness(App(Row(positioned_leaf)))
    with pytest.raises(LayoutError):
        misplaced.turn()

    root_misplaced = TestHarness(App(positioned_leaf))
    with pytest.raises(LayoutError):
        root_misplaced.turn()

    duplicate = TestHarness(
        App(
            Box(
                FixedLeaf(
                    width=10.0,
                    height=10.0,
                    modifiers=(Positioned(left=1.0), Positioned(top=2.0)),
                )
            )
        )
    )
    with pytest.raises(LayoutError):
        duplicate.turn()

    custom = TestHarness(App(MeasureOnlyLayout(children=(positioned_leaf,))))
    with pytest.raises(LayoutError):
        custom.turn()


def test_positioned_validates_conflicting_specs_and_values():
    default = Positioned()
    assert default.left is None
    assert default.top is None
    assert default.right is None
    assert default.bottom is None
    assert default.start is None
    assert default.end is None
    assert default.width is None
    assert default.height is None

    valid = Positioned(left=1, top=2, width=3, height=4)
    assert (valid.left, valid.top, valid.width, valid.height) == (1.0, 2.0, 3.0, 4.0)
    assert Positioned(start=1, end=2, top=3, bottom=4).start == 1.0

    for kwargs in (
        {"left": 1, "start": 2},
        {"right": 1, "end": 2},
        {"left": 1, "right": 2, "width": 3},
        {"start": 1, "end": 2, "width": 3},
        {"left": 1, "end": 2, "width": 3},
        {"start": 1, "right": 2, "width": 3},
        {"top": 1, "bottom": 2, "height": 3},
    ):
        with pytest.raises(ValueError):
            Positioned(**kwargs)

    for name in ("left", "top", "right", "bottom", "start", "end", "width", "height"):
        for invalid in (-1.0, float("nan"), float("inf")):
            with pytest.raises(ValueError):
                Positioned(**{name: invalid})
        with pytest.raises(TypeError):
            Positioned(**{name: "bad"})
