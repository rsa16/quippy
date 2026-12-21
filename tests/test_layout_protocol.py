"""Public-seam tests for the custom Leaf and Layout measure/place protocol."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from quippy import App
from quippy.geometry import Alignment, BoxConstraints, Direction, Offset, Size
from quippy.testing import TestHarness
from quippy.widgets import Box, Composite, Layout, LayoutError, Leaf

pytestmark = pytest.mark.harness


@dataclass(frozen=True, slots=True)
class FixedLeaf(Leaf):
    width: float = 0.0
    height: float = 0.0

    def measure(self, ctx):
        return Size(self.width, self.height)


@dataclass(frozen=True, slots=True)
class RowLayout(Layout):
    gap: float = 0.0

    def measure_policy(self, ctx):
        sizes = []
        for child in ctx.children:
            constraints = BoxConstraints.loose(
                ctx.constraints.max_width, ctx.constraints.max_height
            )
            sizes.append(ctx.measure(child, constraints))

        x = 0.0
        height = 0.0
        for child, size in zip(ctx.children, sizes, strict=True):
            ctx.place(child, Offset(x, 0.0))
            x += size.width + self.gap
            height = max(height, size.height)

        if sizes:
            x -= self.gap
        return ctx.constraints.constrain(Size(x, height))


def _assert_layout_error(widget, expected: str) -> None:
    harness = TestHarness(App(widget))
    with pytest.raises(LayoutError) as raised:
        harness.turn()
    assert str(raised.value) == expected


def test_box_places_children_with_exact_sizes_offsets_and_counts():
    harness = TestHarness(
        App(
            Box(
                FixedLeaf(width=100.0, height=50.0),
                FixedLeaf(width=20.0, height=10.0),
                alignment=Alignment.bottom_right,
            )
        )
    )

    harness.turn()

    tree = harness.node_tree
    assert tree is not None
    assert tree.kind == "layout"
    assert tree.size == Size(800.0, 600.0)
    assert tree.offset == Offset()
    assert [child.size for child in tree.children] == [
        Size(100.0, 50.0),
        Size(20.0, 10.0),
    ]
    assert [child.offset for child in tree.children] == [
        Offset(700.0, 550.0),
        Offset(780.0, 590.0),
    ]
    assert harness.counters.layout_passes == 1
    assert harness.counters.measure_calls == 3


def test_nested_layouts_composites_and_intrinsics_preserve_exact_geometry():
    observed = {}
    measurer = object()

    @dataclass(frozen=True, slots=True)
    class ProbeLayout(Layout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            size = ctx.measure(child, BoxConstraints.loose(800.0, 600.0))
            observed["children"] = ctx.children
            observed["constraints"] = ctx.constraints
            observed["text_measurer"] = ctx.text_measurer
            observed["direction"] = ctx.direction
            observed["min_width"] = ctx.min_intrinsic_width(child)
            observed["max_width"] = ctx.max_intrinsic_width(child, 10.0)
            observed["min_height"] = ctx.min_intrinsic_height(child, 10.0)
            observed["max_height"] = ctx.max_intrinsic_height(child)
            ctx.place(child, Offset(5.0, 7.0))
            return size

    class Root(Composite):
        def compose(self, state):
            yield Box(
                RowLayout(
                    children=(
                        FixedLeaf(width=10.0, height=20.0),
                        FixedLeaf(width=30.0, height=40.0),
                    ),
                    gap=4.0,
                ),
                ProbeLayout(children=(FixedLeaf(width=8.0, height=9.0),)),
            )

    harness = TestHarness(App(Root(), text_measurer=measurer))
    harness.turn()

    tree = harness.node_tree
    assert tree is not None
    assert tree.kind == "composite"
    assert tree.size == Size(800.0, 600.0)
    assert tree.offset == Offset()

    box = tree.children[0]
    assert box.kind == "layout"
    assert box.size == Size(800.0, 600.0)
    assert box.offset == Offset()

    row, probe = box.children
    assert row.size == Size(44.0, 40.0)
    assert row.offset == Offset()
    assert [child.size for child in row.children] == [
        Size(10.0, 20.0),
        Size(30.0, 40.0),
    ]
    assert [child.offset for child in row.children] == [
        Offset(0.0, 0.0),
        Offset(14.0, 0.0),
    ]

    assert probe.size == Size(8.0, 9.0)
    assert probe.offset == Offset()
    assert probe.children[0].size == Size(8.0, 9.0)
    assert probe.children[0].offset == Offset(5.0, 7.0)

    assert isinstance(observed["children"], tuple)
    assert len(observed["children"]) == 1
    assert observed["constraints"] == BoxConstraints(0.0, 800.0, 0.0, 600.0)
    assert observed["text_measurer"] is measurer
    assert observed["direction"] is Direction.LTR
    assert observed["min_width"] == 8.0
    assert observed["max_width"] == 8.0
    assert observed["min_height"] == 9.0
    assert observed["max_height"] == 9.0

    assert harness.counters.layout_passes == 1
    assert harness.counters.measure_calls == 6
    assert harness.counters.builds == 1


def test_viewport_resize_relayouts_exactly_and_updates_measure_counts():
    harness = TestHarness(
        App(Box(FixedLeaf(width=100.0, height=50.0), alignment=Alignment.bottom_right))
    )
    harness.turn()

    first = harness.node_tree
    assert first is not None
    assert first.size == Size(800.0, 600.0)
    assert first.children[0].offset == Offset(700.0, 550.0)
    assert harness.counters.layout_passes == 1
    assert harness.counters.measure_calls == 2

    harness.resize(400.0, 300.0)
    harness.turn()

    second = harness.node_tree
    assert second is not None
    assert second.size == Size(400.0, 300.0)
    assert second.children[0].offset == Offset(300.0, 250.0)
    assert harness.counters.layout_passes == 2
    assert harness.counters.measure_calls == 4


def test_measure_rejects_non_child_node():
    @dataclass(frozen=True, slots=True)
    class MeasuresOutsider(Layout):
        def measure_policy(self, ctx):
            ctx.measure(FixedLeaf(width=1.0, height=1.0), BoxConstraints())
            return Size()

    _assert_layout_error(MeasuresOutsider(), "measure called for a non-child node")


def test_measure_rejects_child_measured_twice():
    @dataclass(frozen=True, slots=True)
    class MeasuresTwice(Layout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            ctx.measure(child, BoxConstraints())
            ctx.measure(child, BoxConstraints())
            return Size()

    _assert_layout_error(
        MeasuresTwice(children=(FixedLeaf(width=1.0, height=1.0),)),
        "child measured more than once in one layout pass",
    )


def test_place_rejects_unmeasured_child():
    @dataclass(frozen=True, slots=True)
    class PlacesBeforeMeasure(Layout):
        def measure_policy(self, ctx):
            ctx.place(ctx.children[0], Offset())
            return Size()

    _assert_layout_error(
        PlacesBeforeMeasure(children=(FixedLeaf(width=1.0, height=1.0),)),
        "place called before measure",
    )


def test_place_rejects_child_placed_twice():
    @dataclass(frozen=True, slots=True)
    class PlacesTwice(Layout):
        def measure_policy(self, ctx):
            child = ctx.children[0]
            ctx.measure(child, BoxConstraints())
            ctx.place(child, Offset())
            ctx.place(child, Offset())
            return Size()

    _assert_layout_error(
        PlacesTwice(children=(FixedLeaf(width=1.0, height=1.0),)),
        "child placed more than once in one layout pass",
    )


def test_place_rejects_non_child_node():
    @dataclass(frozen=True, slots=True)
    class PlacesOutsider(Layout):
        def measure_policy(self, ctx):
            ctx.place(FixedLeaf(width=1.0, height=1.0), Offset())
            return Size()

    _assert_layout_error(PlacesOutsider(), "place called for a non-child node")


def test_layout_rejects_unmeasured_child():
    @dataclass(frozen=True, slots=True)
    class LeavesChildUnmeasured(Layout):
        def measure_policy(self, ctx):
            return Size()

    _assert_layout_error(
        LeavesChildUnmeasured(children=(FixedLeaf(width=1.0, height=1.0),)),
        "Layout left a child unmeasured",
    )


def test_layout_rejects_unplaced_child():
    @dataclass(frozen=True, slots=True)
    class LeavesChildUnplaced(Layout):
        def measure_policy(self, ctx):
            for child in ctx.children:
                ctx.measure(child, BoxConstraints())
            return Size()

    _assert_layout_error(
        LeavesChildUnplaced(children=(FixedLeaf(width=1.0, height=1.0),)),
        "Layout left a child unplaced",
    )


def test_layout_rejects_non_size_result():
    @dataclass(frozen=True, slots=True)
    class ReturnsNonSize(Layout):
        def measure_policy(self, ctx):
            return None

    _assert_layout_error(ReturnsNonSize(), "Layout.measure_policy must return a Size")


def test_leaf_rejects_non_size_result():
    @dataclass(frozen=True, slots=True)
    class ReturnsNonSize(Leaf):
        def measure(self, ctx):
            return object()

    _assert_layout_error(ReturnsNonSize(), "Leaf.measure must return a Size")
