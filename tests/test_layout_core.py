"""Public-seam tests for geometry validation, modifiers, intrinsics, and relayout."""

from __future__ import annotations

import math
from dataclasses import dataclass

import pytest

from quippy import App
from quippy.geometry import (
    Alignment,
    BoxConstraints,
    CrossAxisAlignment,
    Direction,
    EdgeInsets,
    EdgeInsetsDirectional,
    MainAxisAlignment,
    MainAxisSize,
    Offset,
    Rect,
    Size,
)
from quippy.reactive import Signal
from quippy.testing import TestHarness
from quippy.widgets import (
    Align,
    Box,
    Composite,
    Directionality,
    Layout,
    LayoutError,
    Leaf,
    MeasureResult,
    Modifier,
    Padding,
    State,
)
from quippy.widgets import Size as SizeModifier

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0

    def measure(self, ctx):
        return Size(self.width, self.height)


@dataclass(frozen=True, slots=True)
class IntrinsicLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0

    def measure(self, ctx):
        return BoxConstraints.tight(self.width, self.height).constrain(
            Size(self.width, self.height)
        )

    def min_intrinsic_width(self, height, ctx):
        return self.width * 0.5

    def max_intrinsic_width(self, height, ctx):
        return self.width

    def min_intrinsic_height(self, width, ctx):
        return self.height * 0.5

    def max_intrinsic_height(self, width, ctx):
        return self.height


def test_geometry_values_validate_and_compute():
    assert Size(1, 2).width == 1.0
    assert Offset(1, 2) + Offset(3, 4) == Offset(4, 6)
    assert Rect(1, 2, 3, 4).size == Size(3, 4)
    assert Rect(1, 2, 3, 4).offset == Offset(1, 2)

    constraints = BoxConstraints(1, 5, 2, 6)
    assert constraints.constrain(Size(0, 10)) == Size(1, 6)
    assert constraints.tighten(width=10) == BoxConstraints(5, 5, 2, 6)
    assert constraints.tighten(height=0) == BoxConstraints(1, 5, 2, 2)
    assert constraints.enforce(BoxConstraints(3, 10, 0, 4)) == BoxConstraints(3, 5, 2, 4)
    assert BoxConstraints.tight(4, 5).has_tight_width
    assert BoxConstraints.tight(4, 5).has_tight_height
    assert not BoxConstraints().has_tight_width
    assert BoxConstraints.expand().max_width == math.inf
    assert BoxConstraints.loose(math.inf, 3).max_width == math.inf

    assert EdgeInsets(1, 2, 3, 4).horizontal == 4.0
    assert EdgeInsets(1, 2, 3, 4).vertical == 6.0
    assert EdgeInsetsDirectional(1, 2, 3, 4).resolve(Direction.LTR) == EdgeInsets(1, 3, 2, 4)
    assert EdgeInsetsDirectional(1, 2, 3, 4).resolve(Direction.RTL) == EdgeInsets(2, 3, 1, 4)

    for name in (
        "top_left",
        "top_center",
        "top_right",
        "center_left",
        "center",
        "center_right",
        "bottom_left",
        "bottom_center",
        "bottom_right",
    ):
        assert isinstance(getattr(Alignment, name), Alignment)

    assert {item.value for item in Direction} == {"ltr", "rtl"}
    assert {item.value for item in MainAxisAlignment} == {
        "start",
        "center",
        "end",
        "space_between",
        "space_around",
        "space_evenly",
    }
    assert {item.value for item in CrossAxisAlignment} == {"start", "center", "end", "stretch"}
    assert {item.value for item in MainAxisSize} == {"min", "max"}


@pytest.mark.parametrize(
    "factory",
    [
        lambda: Size(float("nan"), 0),
        lambda: Size(float("inf"), 0),
        lambda: Size(-1, 0),
        lambda: Offset(float("inf"), 0),
        lambda: Offset(float("nan"), 0),
        lambda: Rect(0, 0, -1, 0),
        lambda: BoxConstraints(float("nan"), 10, 0, 10),
        lambda: BoxConstraints(0, -1, 0, 10),
        lambda: BoxConstraints(10, 5, 0, 10),
        lambda: BoxConstraints(0, 10, 10, 5),
        lambda: EdgeInsets(-1, 0, 0, 0),
        lambda: EdgeInsetsDirectional(0, 0, float("nan"), 0),
        lambda: Alignment(1.1, 0),
        lambda: Alignment(0, float("nan")),
    ],
)
def test_geometry_construction_rejects_invalid_values(factory):

    with pytest.raises(ValueError):
        factory()


@dataclass(frozen=True, slots=True)
class ProbeLayout(Layout):
    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, BoxConstraints.loose(1000.0, 1000.0))
        ctx.place(child, Offset())
        return size


@dataclass(frozen=True, slots=True)
class ProbeWithRecord(Layout):
    key: str = "probe"

    def measure_policy(self, ctx):
        child = ctx.children[0]
        record = ctx.min_intrinsic_width(child)
        record_box = (
            ctx.max_intrinsic_width(child, 5.0),
            ctx.min_intrinsic_height(child, 5.0),
            ctx.max_intrinsic_height(child),
        )
        size = ctx.measure(child, BoxConstraints.loose(1000.0, 1000.0))
        ctx.place(child, Offset())
        _PROBE_RECORDS.setdefault(self.key, []).append((record, *record_box))
        return size


_PROBE_RECORDS: dict[str, list[tuple[float, float, float, float]]] = {}


@dataclass(frozen=True, slots=True)
class IntrinsicProbe(Layout):
    def measure_policy(self, ctx):
        child = ctx.children[0]
        _PROBE_RECORDS["leaf"] = [
            (
                ctx.min_intrinsic_width(child),
                ctx.max_intrinsic_width(child, 10.0),
                ctx.min_intrinsic_height(child, 10.0),
                ctx.max_intrinsic_height(child),
            )
        ]
        size = ctx.measure(child, BoxConstraints.loose(1000.0, 1000.0))
        ctx.place(child, Offset())
        return size


@dataclass(frozen=True, slots=True)
class FixedColumn(Layout):
    width: float = 100.0

    def measure_policy(self, ctx):
        child = ctx.children[0]
        child_constraints = BoxConstraints(self.width, self.width, 0.0, ctx.constraints.max_height)
        size = ctx.measure(child, child_constraints)
        ctx.place(child, Offset())
        return ctx.constraints.constrain(Size(self.width, size.height))


@dataclass(frozen=True, slots=True)
class ClampedLeaf(Leaf):
    width: float = 10.0
    height: float = 20.0

    def measure(self, ctx):
        return ctx.constraints.constrain(Size(self.width, self.height))


@dataclass(frozen=True, slots=True)
class ShiftModifier(Modifier):
    dx: float = 5.0

    def measure(self, next_measure, constraints, ctx):
        inner = next_measure(constraints)
        return MeasureResult(
            inner.size,
            lambda offset: inner.place(Offset(offset.x + self.dx, offset.y)),
        )

    def min_intrinsic_width(self, next_fn, height, ctx):
        return next_fn(height) + self.dx


@dataclass(frozen=True, slots=True)
class DoubleNextModifier(Modifier):
    def measure(self, next_measure, constraints, ctx):
        next_measure(constraints)
        return next_measure(constraints)


def test_padding_modifier_measures_intrinsics_and_translates_children():
    harness = TestHarness(
        App(
            Box(
                Box(
                    FixedLeaf(width=10.0, height=20.0),
                    modifiers=(Padding(EdgeInsets(4, 5, 6, 7)),),
                )
            )
        )
    )

    harness.turn()

    root = harness.node_tree
    assert root is not None
    padded = root.children[0]
    assert padded.size == Size(20.0, 32.0)
    assert padded.offset == Offset()
    leaf = padded.children[0]
    assert leaf.size == Size(10.0, 20.0)
    assert leaf.offset == Offset(4.0, 5.0)


def test_directional_padding_flips_start_and_end_under_rtl():
    harness = TestHarness(
        App(
            Directionality(
                direction=Direction.RTL,
                child=Box(
                    Box(
                        FixedLeaf(width=10.0, height=20.0),
                        modifiers=(
                            Padding(
                                EdgeInsetsDirectional(start=2.0, end=10.0, top=3.0, bottom=7.0)
                            ),
                        ),
                    )
                ),
            )
        )
    )

    harness.turn()

    padded = harness.node_tree.children[0].children[0]
    assert padded.size == Size(22.0, 30.0)
    assert padded.children[0].offset == Offset(10.0, 3.0)


def test_size_and_align_modifiers_measure_place_and_intrinsics():
    harness = TestHarness(
        App(
            Box(
                Box(
                    FixedLeaf(width=10.0, height=20.0),
                    modifiers=(SizeModifier(width=100.0, height=50.0),),
                ),
                Box(
                    FixedLeaf(width=10.0, height=20.0),
                    modifiers=(Align(Alignment.center),),
                ),
            )
        )
    )

    harness.turn()

    box = harness.node_tree
    sized, aligned = box.children
    assert sized.size == Size(100.0, 50.0)
    assert sized.children[0].offset == Offset()
    assert aligned.size == Size(800.0, 600.0)
    assert aligned.children[0].offset == Offset(395.0, 290.0)

    _PROBE_RECORDS.clear()
    leaf = IntrinsicLeaf(
        width=10.0,
        height=20.0,
        modifiers=(Padding(EdgeInsets(1, 2, 3, 4)), SizeModifier(width=100.0)),
    )
    harness2 = TestHarness(App(IntrinsicProbe(children=(leaf,))))

    harness2.turn()

    assert _PROBE_RECORDS["leaf"] == [(104.0, 104.0, 16.0, 26.0)]


def test_modifier_chain_translates_placement_and_at_most_once_next_measure():
    harness = TestHarness(
        App(
            Box(
                Box(
                    FixedLeaf(width=10.0, height=20.0),
                    modifiers=(ShiftModifier(dx=7.0),),
                )
            )
        )
    )

    harness.turn()

    shifted = harness.node_tree.children[0]
    assert shifted.children[0].offset == Offset(7.0, 0.0)

    with pytest.raises(LayoutError):
        TestHarness(App(Box(FixedLeaf(), modifiers=(DoubleNextModifier(),)))).turn()


def test_modifier_validation_errors():
    with pytest.raises(TypeError):
        Padding("bad")

    with pytest.raises(TypeError):
        Padding(insets=EdgeInsets(), padding=EdgeInsets())

    with pytest.raises(ValueError):
        SizeModifier(width=-1.0)

    with pytest.raises(ValueError):
        SizeModifier(height=float("nan"))

    with pytest.raises(TypeError):
        Align("center")

    with pytest.raises(TypeError):
        Directionality(direction="rtl", child=FixedLeaf())


def test_leaf_intrinsics_are_exact_on_demand_without_extra_measure_calls():
    _PROBE_RECORDS.clear()
    harness = TestHarness(App(IntrinsicProbe(children=(IntrinsicLeaf(width=10.0, height=20.0),))))

    harness.turn()

    assert _PROBE_RECORDS["leaf"] == [(5.0, 10.0, 10.0, 20.0)]
    assert harness.counters.measure_calls == 2


def test_interior_intrinsics_are_zero_before_measure_and_settle_after_pass():
    _PROBE_RECORDS.clear()
    interior = Box(FixedLeaf(width=10.0, height=20.0))
    harness = TestHarness(
        App(
            Box(ProbeWithRecord(key="settle", children=(interior,))),
        )
    )

    harness.turn()

    assert _PROBE_RECORDS["settle"][-1] == (0.0, 0.0, 0.0, 0.0)

    harness.resize(400.0, 300.0)

    harness.turn()

    assert _PROBE_RECORDS["settle"][-1] == (10.0, 10.0, 20.0, 20.0)


def test_clean_child_reuses_cached_result_when_sibling_relayouts():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(10.0)
            signals.append(state.width)
            return state

        def compose(self, state):
            yield Box(
                Box(FixedLeaf(width=state.width.value, height=20.0)),
                Box(FixedLeaf(width=30.0, height=40.0)),
            )

    harness = TestHarness(App(Root()))

    harness.turn()

    assert harness.counters.measure_calls == 5

    signals[0].set(15.0)

    harness.turn()

    assert harness.counters.measure_calls == 8
    root = harness.node_tree.children[0]
    assert root.children[0].children[0].size == Size(15.0, 20.0)
    assert root.children[1].size == Size(30.0, 40.0)


def test_per_axis_relayout_boundary_stops_width_but_not_loose_height():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(10.0)
            state.height = Signal(20.0)
            signals.extend([state.width, state.height])
            return state

        def compose(self, state):
            yield Box(
                FixedColumn(
                    children=(ClampedLeaf(width=state.width.value, height=state.height.value),)
                )
            )

    harness = TestHarness(App(Root()))

    harness.turn()

    assert harness.counters.measure_calls == 3
    column = harness.node_tree.children[0].children[0]
    assert column.size == Size(100.0, 20.0)
    assert column.children[0].offset == Offset()

    signals[0].set(30.0)

    harness.turn()

    assert harness.counters.measure_calls == 4
    column = harness.node_tree.children[0].children[0]
    assert column.size == Size(100.0, 20.0)
    assert column.children[0].size == Size(100.0, 20.0)
    assert column.children[0].offset == Offset()

    signals[1].set(35.0)

    harness.turn()

    assert harness.counters.measure_calls == 7
    column = harness.node_tree.children[0].children[0]
    assert column.size == Size(100.0, 35.0)
    assert column.children[0].size == Size(100.0, 35.0)


def test_size_modifier_clamps_leaf_and_leaf_default_intrinsic_answers_before_measure():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(width=10.0, height=20.0, modifiers=(SizeModifier(width=100.0),)),
            )
        )
    )

    harness.turn()

    assert harness.node_tree.children[0].size == Size(100.0, 20.0)

    _PROBE_RECORDS.clear()
    harness2 = TestHarness(App(IntrinsicProbe(children=(FixedLeaf(width=12.0, height=34.0),))))

    harness2.turn()

    assert _PROBE_RECORDS["leaf"] == [(12.0, 12.0, 34.0, 34.0)]


def test_directionality_provides_committed_direction_and_root_default():
    seen = []

    @dataclass(frozen=True, slots=True)
    class DirectionProbe(Layout):
        def measure_policy(self, ctx):
            seen.append(ctx.direction)
            child = ctx.children[0]
            size = ctx.measure(child, ctx.constraints)
            ctx.place(child, Offset())
            return size

    harness = TestHarness(
        App(
            Box(
                DirectionProbe(children=(FixedLeaf(),)),
                Directionality(
                    direction=Direction.RTL, child=DirectionProbe(children=(FixedLeaf(),))
                ),
            )
        )
    )

    harness.turn()

    assert seen == [Direction.LTR, Direction.RTL]

    rtl = TestHarness(App(DirectionProbe(children=(FixedLeaf(),)), direction=Direction.RTL))

    rtl.turn()

    assert seen[-1] is Direction.RTL

    with pytest.raises(TypeError):
        Directionality(direction=Signal(Direction.RTL), child=FixedLeaf())


@dataclass(frozen=True, slots=True)
class PinnedParent(Layout):
    width: float = 100.0
    height: float = 100.0

    def measure_policy(self, ctx):
        child = ctx.children[0]
        size = ctx.measure(child, BoxConstraints.tight(self.width, self.height))
        ctx.place(child, Offset())
        return ctx.constraints.constrain(size)


@dataclass(frozen=True, slots=True)
class DirectionalIntrinsicLeaf(Leaf):
    def measure(self, ctx):
        return Size(10.0, 20.0)

    def min_intrinsic_width(self, height, ctx):
        return 50.0 if ctx.direction is Direction.RTL else 5.0


def test_cached_ancestor_placement_uses_latest_descendant_result():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(10.0)
            state.sibling = Signal(20.0)
            signals.extend([state.width, state.sibling])
            return state

        def compose(self, state):
            yield Box(
                PinnedParent(
                    children=(
                        Box(
                            FixedLeaf(width=state.width.value, height=30.0),
                            alignment=Alignment.center_right,
                        ),
                    )
                ),
                Box(FixedLeaf(width=5.0, height=state.sibling.value)),
            )

    harness = TestHarness(App(Root()))

    harness.turn()

    root = harness.node_tree.children[0]
    boundary = root.children[0].children[0]
    assert boundary.children[0].offset == Offset(90.0, 35.0)

    signals[0].set(30.0)

    harness.turn()

    root = harness.node_tree.children[0]
    boundary = root.children[0].children[0]
    assert boundary.children[0].offset == Offset(70.0, 35.0)

    signals[1].set(25.0)

    harness.turn()

    root = harness.node_tree.children[0]
    boundary = root.children[0].children[0]
    assert boundary.children[0].offset == Offset(70.0, 35.0)


def test_default_leaf_intrinsics_ignore_measured_constraints():
    recorded = []

    @dataclass(frozen=True, slots=True)
    class MeasureThenIntrinsic(Layout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            ctx.measure(child, BoxConstraints.tight(100.0, 100.0))
            recorded.append(
                (
                    ctx.min_intrinsic_width(child, 20.0),
                    ctx.max_intrinsic_width(child, 20.0),
                    ctx.min_intrinsic_height(child, 10.0),
                    ctx.max_intrinsic_height(child, 10.0),
                )
            )
            ctx.place(child, Offset())
            return Size(100.0, 100.0)

    harness = TestHarness(
        App(Box(MeasureThenIntrinsic(children=(ClampedLeaf(width=10.0, height=20.0),))))
    )

    harness.turn()

    assert recorded == [(10.0, 10.0, 20.0, 20.0)]


def test_leaf_intrinsic_hooks_receive_inherited_rtl_direction_before_measure():
    _PROBE_RECORDS.clear()
    harness = TestHarness(
        App(
            Directionality(
                direction=Direction.RTL,
                child=IntrinsicProbe(children=(DirectionalIntrinsicLeaf(),)),
            )
        )
    )

    harness.turn()

    assert _PROBE_RECORDS["leaf"][0][0] == 50.0


def test_default_leaf_intrinsics_follow_current_widget_spec():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(12.0)
            signals.append(state.width)
            return state

        def compose(self, state):
            yield Box(
                ProbeWithRecord(
                    key="changing",
                    children=(FixedLeaf(width=state.width.value, height=34.0),),
                )
            )

    _PROBE_RECORDS.clear()
    harness = TestHarness(App(Root()))

    harness.turn()

    assert _PROBE_RECORDS["changing"][-1][0] == 12.0

    signals[0].set(34.0)

    harness.turn()

    assert _PROBE_RECORDS["changing"][-1][0] == 34.0


def test_directionality_child_change_respects_tight_boundary_measure_count():
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.width = Signal(10.0)
            signals.append(state.width)
            return state

        def compose(self, state):
            yield Box(
                PinnedParent(
                    children=(
                        Directionality(
                            direction=Direction.RTL,
                            child=ClampedLeaf(width=state.width.value, height=20.0),
                        ),
                    )
                )
            )

    harness = TestHarness(App(Root()))

    harness.turn()

    assert harness.counters.measure_calls == 4

    signals[0].set(30.0)

    harness.turn()

    assert harness.counters.measure_calls == 5


def test_reactive_read_during_layout_is_rejected():
    signal = Signal(10.0)

    @dataclass(frozen=True, slots=True)
    class ReadsSignal(Layout):
        def measure_policy(self, ctx):
            return Size(signal.value, 10.0)

    harness = TestHarness(App(ReadsSignal()))

    with pytest.raises(RuntimeError, match="reactive reads during layout are forbidden"):
        harness.turn()
