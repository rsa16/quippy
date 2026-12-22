"""Public-seam tests for Row, Column, Weight, and main-axis layout."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pytest

from quippy import App
from quippy.geometry import (
    BoxConstraints,
    CrossAxisAlignment,
    Direction,
    MainAxisAlignment,
    MainAxisSize,
    Offset,
    Size,
)
from quippy.reactive import Signal
from quippy.testing import TestHarness
from quippy.widgets import (
    Box,
    Column,
    Composite,
    Directionality,
    Layout,
    LayoutError,
    Leaf,
    Row,
    State,
    Weight,
)
from quippy.widgets import Size as SizeModifier

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 0.0
    height: float = 0.0

    def measure(self, ctx):
        return Size(self.width, self.height)


@dataclass(frozen=True, slots=True)
class ConstrainedLeaf(Leaf):
    width: float = 0.0
    height: float = 0.0

    def measure(self, ctx):
        return ctx.constraints.constrain(Size(self.width, self.height))


@dataclass(frozen=True, slots=True)
class MeasureChild(Layout):
    constraints: BoxConstraints = field(default_factory=BoxConstraints)

    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, self.constraints)
        ctx.place(child, Offset())
        return size


@dataclass(frozen=True, slots=True)
class IntrinsicLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0

    def measure(self, ctx):
        return ctx.constraints.constrain(Size(self.width, self.height))

    def min_intrinsic_width(self, height, ctx):
        return self.width * 0.5

    def max_intrinsic_width(self, height, ctx):
        return self.width

    def min_intrinsic_height(self, width, ctx):
        return self.height * 0.5

    def max_intrinsic_height(self, width, ctx):
        return self.height


_INTRINSICS: dict[str, tuple[float, float, float, float]] = {}


@dataclass(frozen=True, slots=True)
class IntrinsicProbe(Layout):
    key: str = "probe"

    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, BoxConstraints.loose(800.0, 600.0))
        _INTRINSICS[self.key] = (
            ctx.min_intrinsic_width(child),
            ctx.max_intrinsic_width(child),
            ctx.min_intrinsic_height(child, 100.0),
            ctx.max_intrinsic_height(child, 100.0),
        )
        ctx.place(child, Offset())
        return size


def test_row_and_column_validate_construction_values():
    assert Row().gap == 0.0
    assert Row().main_axis_alignment is MainAxisAlignment.START
    assert Row().cross_axis_alignment is CrossAxisAlignment.START
    assert Row().main_axis_size is MainAxisSize.MAX
    assert Column(gap=4.0).gap == 4.0

    invalid_gaps = (-1.0, float("nan"), float("inf"))
    for invalid in invalid_gaps:
        with pytest.raises(ValueError):
            Row(gap=invalid)
        with pytest.raises(ValueError):
            Column(gap=invalid)

    with pytest.raises(TypeError):
        Row(main_axis_alignment="start")
    with pytest.raises(TypeError):
        Row(cross_axis_alignment="start")
    with pytest.raises(TypeError):
        Column(main_axis_size="min")
    with pytest.raises(TypeError):
        Row("not a widget")


@pytest.mark.parametrize("flex", [0.0, -1.0, float("nan"), float("inf"), -math.inf])
def test_weight_validates_positive_finite_flex(flex):
    with pytest.raises(ValueError):
        Weight(flex=flex)


def test_weight_defaults_to_flex_one():
    assert Weight().flex == 1.0
    assert Weight(flex=2).flex == 2.0

    with pytest.raises(TypeError):
        Weight(flex="1")


def test_row_measures_fixed_children_with_gaps_and_content_sizing():
    harness = TestHarness(
        App(
            Box(
                Row(
                    FixedLeaf(width=20.0, height=10.0),
                    FixedLeaf(width=0.0, height=5.0),
                    FixedLeaf(width=30.0, height=20.0),
                    gap=10.0,
                    main_axis_size=MainAxisSize.MIN,
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.size == Size(70.0, 20.0)
    assert [child.size for child in row.children] == [
        Size(20.0, 10.0),
        Size(0.0, 5.0),
        Size(30.0, 20.0),
    ]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(30.0, 0.0),
        Offset(40.0, 0.0),
    ]


def test_column_measures_fixed_children_with_gaps_and_fills_bounded_main_axis():
    harness = TestHarness(
        App(
            Box(
                Column(
                    FixedLeaf(width=10.0, height=20.0),
                    FixedLeaf(width=30.0, height=0.0),
                    FixedLeaf(width=20.0, height=30.0),
                    gap=5.0,
                )
            )
        )
    )

    harness.turn()

    column = harness.node_tree.children[0]
    assert column.size == Size(30.0, 600.0)
    assert [child.offset for child in column.children] == [
        Offset(0.0, 0.0),
        Offset(0.0, 25.0),
        Offset(0.0, 30.0),
    ]


def test_overflowing_fixed_children_keep_measured_sizes_without_shrinking():
    harness = TestHarness(
        App(
            Box(
                Row(
                    FixedLeaf(width=60.0, height=10.0),
                    FixedLeaf(width=60.0, height=10.0),
                    gap=10.0,
                    modifiers=(SizeModifier(width=100.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.size == Size(100.0, 10.0)
    assert [child.size for child in row.children] == [Size(60.0, 10.0), Size(60.0, 10.0)]
    assert [child.offset for child in row.children] == [Offset(0.0, 0.0), Offset(70.0, 0.0)]


@pytest.mark.parametrize(
    ("alignment", "expected_x"),
    [
        (MainAxisAlignment.START, (0.0, 15.0)),
        (MainAxisAlignment.CENTER, (32.5, 47.5)),
        (MainAxisAlignment.END, (65.0, 80.0)),
        (MainAxisAlignment.SPACE_BETWEEN, (0.0, 80.0)),
        (MainAxisAlignment.SPACE_AROUND, (16.25, 63.75)),
        (MainAxisAlignment.SPACE_EVENLY, (65.0 / 3.0, 175.0 / 3.0)),
    ],
)
def test_row_main_axis_alignment_distributes_free_space(alignment, expected_x):
    harness = TestHarness(
        App(
            Box(
                Row(
                    FixedLeaf(width=10.0, height=10.0),
                    FixedLeaf(width=20.0, height=10.0),
                    gap=5.0,
                    main_axis_alignment=alignment,
                    modifiers=(SizeModifier(width=100.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert [child.offset.x for child in row.children] == pytest.approx(list(expected_x))
    assert all(child.offset.y == 0.0 for child in row.children)


@pytest.mark.parametrize(
    ("alignment", "expected_y"),
    [
        (CrossAxisAlignment.START, (0.0, 0.0)),
        (CrossAxisAlignment.CENTER, (5.0, 0.0)),
        (CrossAxisAlignment.END, (10.0, 0.0)),
    ],
)
def test_row_cross_axis_alignment_positions_each_child(alignment, expected_y):
    harness = TestHarness(
        App(
            Box(
                Row(
                    FixedLeaf(width=10.0, height=10.0),
                    FixedLeaf(width=20.0, height=20.0),
                    cross_axis_alignment=alignment,
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.size.height == 20.0
    assert [child.offset.y for child in row.children] == list(expected_y)


def test_stretch_measures_children_tight_on_cross_axis_for_row_and_column():
    row_harness = TestHarness(
        App(
            Box(
                Row(
                    ConstrainedLeaf(width=10.0, height=10.0),
                    ConstrainedLeaf(width=20.0, height=20.0),
                    cross_axis_alignment=CrossAxisAlignment.STRETCH,
                    modifiers=(SizeModifier(width=100.0, height=50.0),),
                )
            )
        )
    )
    row_harness.turn()

    row = row_harness.node_tree.children[0]
    assert row.size == Size(100.0, 50.0)
    assert [child.size for child in row.children] == [
        Size(10.0, 50.0),
        Size(20.0, 50.0),
    ]
    assert [child.offset for child in row.children] == [Offset(0.0, 0.0), Offset(10.0, 0.0)]

    column_harness = TestHarness(
        App(
            Box(
                Column(
                    ConstrainedLeaf(width=10.0, height=10.0),
                    ConstrainedLeaf(width=20.0, height=20.0),
                    cross_axis_alignment=CrossAxisAlignment.STRETCH,
                    modifiers=(SizeModifier(width=50.0, height=100.0),),
                )
            )
        )
    )
    column_harness.turn()

    column = column_harness.node_tree.children[0]
    assert column.size == Size(50.0, 100.0)
    assert [child.size for child in column.children] == [
        Size(50.0, 10.0),
        Size(50.0, 20.0),
    ]
    assert [child.offset for child in column.children] == [
        Offset(0.0, 0.0),
        Offset(0.0, 10.0),
    ]


def test_row_under_rtl_reverses_main_order_and_start_end():
    harness = TestHarness(
        App(
            Box(
                Directionality(
                    direction=Direction.RTL,
                    child=Row(
                        FixedLeaf(width=10.0, height=10.0),
                        FixedLeaf(width=20.0, height=10.0),
                        gap=5.0,
                        modifiers=(SizeModifier(width=100.0),),
                    ),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0].children[0]
    assert [child.offset.x for child in row.children] == [90.0, 65.0]

    end_harness = TestHarness(
        App(
            Box(
                Directionality(
                    direction=Direction.RTL,
                    child=Row(
                        FixedLeaf(width=10.0, height=10.0),
                        FixedLeaf(width=20.0, height=10.0),
                        gap=5.0,
                        main_axis_alignment=MainAxisAlignment.END,
                        modifiers=(SizeModifier(width=100.0),),
                    ),
                )
            )
        )
    )
    end_harness.turn()

    end_row = end_harness.node_tree.children[0].children[0]
    assert [child.offset.x for child in end_row.children] == [25.0, 0.0]


def test_column_under_rtl_flips_horizontal_cross_start_end_but_not_vertical_main():
    harness = TestHarness(
        App(
            Box(
                Directionality(
                    direction=Direction.RTL,
                    child=Column(
                        FixedLeaf(width=10.0, height=10.0),
                        FixedLeaf(width=20.0, height=20.0),
                        cross_axis_alignment=CrossAxisAlignment.START,
                        modifiers=(SizeModifier(width=100.0),),
                    ),
                )
            )
        )
    )

    harness.turn()

    column = harness.node_tree.children[0].children[0]
    assert column.size == Size(100.0, 600.0)
    assert [child.offset.x for child in column.children] == [90.0, 80.0]
    assert [child.offset.y for child in column.children] == [0.0, 10.0]

    end_harness = TestHarness(
        App(
            Box(
                Directionality(
                    direction=Direction.RTL,
                    child=Column(
                        FixedLeaf(width=10.0, height=10.0),
                        FixedLeaf(width=20.0, height=20.0),
                        cross_axis_alignment=CrossAxisAlignment.END,
                        modifiers=(SizeModifier(width=100.0),),
                    ),
                )
            )
        )
    )
    end_harness.turn()

    end_column = end_harness.node_tree.children[0].children[0]
    assert [child.offset.x for child in end_column.children] == [0.0, 0.0]


def test_row_and_column_intrinsics_sum_main_and_max_cross_ignoring_gap_count():
    _INTRINSICS.clear()
    row = Row(
        IntrinsicLeaf(width=10.0, height=20.0),
        IntrinsicLeaf(width=30.0, height=40.0, modifiers=(Weight(2.0),)),
        gap=5.0,
    )
    harness = TestHarness(App(IntrinsicProbe(key="row", children=(row,))))
    harness.turn()

    assert _INTRINSICS["row"] == (25.0, 45.0, 20.0, 40.0)

    _INTRINSICS.clear()
    column = Column(
        IntrinsicLeaf(width=10.0, height=20.0),
        IntrinsicLeaf(width=30.0, height=40.0, modifiers=(Weight(2.0),)),
        gap=5.0,
    )
    harness2 = TestHarness(App(IntrinsicProbe(key="column", children=(column,))))
    harness2.turn()

    assert _INTRINSICS["column"] == (15.0, 30.0, 35.0, 65.0)


def test_weighted_children_split_remaining_main_space_in_row():
    harness = TestHarness(
        App(
            Box(
                Row(
                    ConstrainedLeaf(width=20.0, height=20.0),
                    ConstrainedLeaf(width=5.0, height=5.0, modifiers=(Weight(1.0),)),
                    ConstrainedLeaf(width=5.0, height=5.0, modifiers=(Weight(3.0),)),
                    gap=10.0,
                    modifiers=(SizeModifier(width=200.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.size == Size(200.0, 20.0)
    assert [child.size for child in row.children] == [
        Size(20.0, 20.0),
        Size(40.0, 5.0),
        Size(120.0, 5.0),
    ]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(30.0, 0.0),
        Offset(80.0, 0.0),
    ]
    assert harness.counters.measure_calls == 5


def test_weighted_children_split_remaining_main_space_in_column():
    harness = TestHarness(
        App(
            Box(
                Column(
                    ConstrainedLeaf(width=20.0, height=20.0),
                    ConstrainedLeaf(width=5.0, height=5.0, modifiers=(Weight(1.0),)),
                    ConstrainedLeaf(width=5.0, height=5.0, modifiers=(Weight(3.0),)),
                    gap=10.0,
                    modifiers=(SizeModifier(height=200.0),),
                )
            )
        )
    )

    harness.turn()

    column = harness.node_tree.children[0]
    assert column.size == Size(20.0, 200.0)
    assert [child.size for child in column.children] == [
        Size(20.0, 20.0),
        Size(5.0, 40.0),
        Size(5.0, 120.0),
    ]
    assert [child.offset for child in column.children] == [
        Offset(0.0, 0.0),
        Offset(0.0, 30.0),
        Offset(0.0, 80.0),
    ]


def test_weighted_child_size_modifier_cannot_enlarge_tight_share():
    harness = TestHarness(
        App(
            Box(
                Row(
                    ConstrainedLeaf(
                        width=500.0,
                        height=10.0,
                        modifiers=(Weight(1.0), SizeModifier(width=500.0)),
                    ),
                    modifiers=(SizeModifier(width=100.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.children[0].size == Size(100.0, 10.0)
    assert row.children[0].offset == Offset(0.0, 0.0)


def test_weighted_child_in_unbounded_main_axis_raises_layout_error():
    row_harness = TestHarness(
        App(
            MeasureChild(
                constraints=BoxConstraints.loose(math.inf, 100.0),
                children=(
                    Row(
                        ConstrainedLeaf(
                            width=10.0,
                            height=10.0,
                            modifiers=(Weight(1.0),),
                        )
                    ),
                ),
            )
        )
    )

    with pytest.raises(LayoutError):
        row_harness.turn()

    column_harness = TestHarness(
        App(
            MeasureChild(
                constraints=BoxConstraints.loose(100.0, math.inf),
                children=(
                    Column(
                        ConstrainedLeaf(
                            width=10.0,
                            height=10.0,
                            modifiers=(Weight(1.0),),
                        )
                    ),
                ),
            )
        )
    )

    with pytest.raises(LayoutError):
        column_harness.turn()


def test_negative_remaining_main_space_clamps_weighted_shares_to_zero():
    harness = TestHarness(
        App(
            Box(
                Row(
                    FixedLeaf(width=120.0, height=10.0),
                    ConstrainedLeaf(width=5.0, height=5.0, modifiers=(Weight(1.0),)),
                    gap=10.0,
                    modifiers=(SizeModifier(width=100.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.size == Size(100.0, 10.0)
    assert [child.size for child in row.children] == [Size(120.0, 10.0), Size(0.0, 5.0)]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(130.0, 0.0),
    ]


def test_duplicate_weight_on_child_raises_layout_error():
    harness = TestHarness(
        App(
            Row(
                FixedLeaf(
                    width=10.0,
                    height=10.0,
                    modifiers=(Weight(1.0), Weight(2.0)),
                )
            )
        )
    )

    with pytest.raises(LayoutError):
        harness.turn()


def test_weight_outside_row_or_column_raises_layout_error():
    box_harness = TestHarness(
        App(Box(FixedLeaf(width=10.0, height=10.0, modifiers=(Weight(1.0),))))
    )

    with pytest.raises(LayoutError):
        box_harness.turn()

    custom_harness = TestHarness(
        App(MeasureChild(children=(FixedLeaf(width=10.0, height=10.0, modifiers=(Weight(1.0),)),)))
    )

    with pytest.raises(LayoutError):
        custom_harness.turn()


def test_weighted_child_under_stretch_gets_tight_cross_and_main_share():
    harness = TestHarness(
        App(
            Box(
                Row(
                    ConstrainedLeaf(
                        width=5.0,
                        height=5.0,
                        modifiers=(Weight(1.0),),
                    ),
                    cross_axis_alignment=CrossAxisAlignment.STRETCH,
                    modifiers=(SizeModifier(width=100.0, height=50.0),),
                )
            )
        )
    )

    harness.turn()

    row = harness.node_tree.children[0]
    assert row.children[0].size == Size(100.0, 50.0)
    assert row.children[0].offset == Offset(0.0, 0.0)


def test_reactive_weight_change_relayouts_tight_stretch_parent():
    signals: list[Signal[float]] = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.flex = Signal(1.0)
            signals.append(state.flex)
            return state

        def compose(self, state):
            yield Box(
                Row(
                    ConstrainedLeaf(
                        width=5.0,
                        height=5.0,
                        modifiers=(Weight(state.flex.value),),
                    ),
                    ConstrainedLeaf(
                        width=5.0,
                        height=5.0,
                        modifiers=(Weight(1.0),),
                    ),
                    cross_axis_alignment=CrossAxisAlignment.STRETCH,
                    modifiers=(SizeModifier(width=100.0, height=50.0),),
                )
            )

    harness = TestHarness(App(Root()))
    harness.turn()

    row = harness.node_tree.children[0].children[0]
    assert [child.size for child in row.children] == [
        Size(50.0, 50.0),
        Size(50.0, 50.0),
    ]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(50.0, 0.0),
    ]

    signals[0].set(3.0)
    harness.turn()

    row = harness.node_tree.children[0].children[0]
    assert [child.size for child in row.children] == [
        Size(75.0, 50.0),
        Size(25.0, 50.0),
    ]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(75.0, 0.0),
    ]


def test_row_stretch_rejects_unbounded_cross_axis():
    harness = TestHarness(
        App(
            MeasureChild(
                constraints=BoxConstraints.loose(math.inf, math.inf),
                children=(
                    Row(
                        FixedLeaf(width=10.0, height=10.0),
                        cross_axis_alignment=CrossAxisAlignment.STRETCH,
                    ),
                ),
            )
        )
    )

    with pytest.raises(LayoutError):
        harness.turn()
