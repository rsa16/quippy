"""Public-seam tests for widget spec reconciliation and invalidation scopes."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from quippy import App
from quippy.geometry import Size
from quippy.reactive import Signal, batch
from quippy.runtime import Runtime
from quippy.semantics import Semantics, SemanticsRole
from quippy.style import Color, Style, SurfaceStyle
from quippy.testing import FakePlatformBackend, RecordingRendererBackend, TestHarness
from quippy.widgets import Box, Composite, Leaf, State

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


def test_reconcile_runs_mount_update_and_unmount_hooks_in_order():
    log = []
    signals = []

    @dataclass(frozen=True, slots=True)
    class HookChild(Composite):
        label: str = "a"

        def compose(self, state):
            log.append(f"child_build:{self.label}")
            yield Box()

        def on_mount(self):
            log.append("child_mount")

        def on_update(self, prev):
            log.append(f"child_update:{prev.label}->{self.label}")

        def on_unmount(self):
            log.append("child_unmount")

    class HookParent(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            signals.append(state.label)
            return state

        def compose(self, state):
            log.append("parent_build")
            yield Box(HookChild(label=state.label.value))

        def on_mount(self):
            log.append("parent_mount")

        def on_unmount(self):
            log.append("parent_unmount")

    harness = TestHarness(App(HookParent()))

    try:
        assert log == [
            "parent_build",
            "child_build:a",
            "parent_mount",
            "child_mount",
        ]
        log.clear()
        harness.turn()
        assert log == []

        signals[0].set("b")
        harness.turn()
        assert log == ["parent_build", "child_update:a->b", "child_build:b"]
        assert harness.counters.builds == 2
        assert harness.counters.rebuilds == 2

        log.clear()
        harness.close()
        assert log == ["child_unmount", "parent_unmount"]
    finally:
        harness.close()


def test_reconcile_preserves_state_and_reconciles_layout_slots_positionally():
    log = []
    states = []
    signals = []

    class ManagedState(State):
        def __init__(self, name):
            super().__init__()
            self.name = name

        def dispose(self):
            log.append(f"dispose:{self.name}")
            super().dispose()

    @dataclass(frozen=True, slots=True)
    class Probe(Composite):
        name: str = "a"

        def create_state(self):
            state = ManagedState(self.name)
            state.value = Signal(0)
            state.effect(lambda: log.append(f"effect:{state.name}:{state.value.value}"))
            states.append(state)
            signals.append(state.value)
            return state

        def compose(self, state):
            log.append(f"build:{state.name}")
            yield Box()

        def on_mount(self):
            log.append(f"mount:{self.name}")

        def on_update(self, prev):
            log.append(f"update:{prev.name}->{self.name}")

        def on_unmount(self):
            log.append(f"unmount:{self.name}")

    parent_signals = []

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.names = Signal(("a", "b"))
            parent_signals.append(state.names)
            return state

        def compose(self, state):
            log.append("build:parent")
            yield Box(*(Probe(name=name) for name in state.names.value))

        def on_mount(self):
            log.append("mount:parent")

    harness = TestHarness(App(Parent()))

    try:
        assert log == [
            "build:parent",
            "effect:a:0",
            "build:a",
            "effect:b:0",
            "build:b",
            "mount:parent",
            "mount:a",
            "mount:b",
        ]
        assert len(states) == 2

        log.clear()
        parent_signals[0].set(("a", "c", "d"))
        harness.turn()

        assert log == [
            "build:parent",
            "update:b->c",
            "build:b",
            "effect:d:0",
            "build:d",
            "mount:d",
        ]
        assert len(states) == 3
        assert [child.widget.name for child in harness.node_tree.children[0].children] == [
            "a",
            "c",
            "d",
        ]

        log.clear()
        signals[1].set(5)
        harness.turn()
        assert log == ["effect:b:5"]

        log.clear()
        parent_signals[0].set(("c",))
        harness.turn()

        assert log == [
            "build:parent",
            "update:a->c",
            "build:a",
            "unmount:c",
            "dispose:b",
            "unmount:d",
            "dispose:d",
        ]
        assert len(states) == 3
        assert [child.widget.name for child in harness.node_tree.children[0].children] == ["c"]
    finally:
        harness.close()


def test_reconcile_replaces_types_and_removes_nodes_disposing_state_and_effects():
    log = []
    signals = []

    class ManagedState(State):
        def __init__(self, name):
            super().__init__()
            self.name = name

        def dispose(self):
            log.append(f"dispose:{self.name}")
            super().dispose()

    class ChildA(Composite):
        def create_state(self):
            state = ManagedState("a")
            state.value = Signal(0)
            state.effect(lambda: log.append(f"effect:a:{state.value.value}"))
            signals.append(state.value)
            return state

        def compose(self, state):
            yield Box()

        def on_unmount(self):
            log.append("unmount:a")

    class ChildB(Composite):
        def create_state(self):
            state = ManagedState("b")
            state.value = Signal(0)
            state.effect(lambda: log.append(f"effect:b:{state.value.value}"))
            signals.append(state.value)
            return state

        def compose(self, state):
            yield Box()

        def on_unmount(self):
            log.append("unmount:b")

    parent_signals = []

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.mode = Signal("a")
            parent_signals.append(state.mode)
            return state

        def compose(self, state):
            mode = state.mode.value
            if mode == "a":
                yield Box(ChildA())
            elif mode == "b":
                yield Box(ChildB())
            else:
                yield Box()

    harness = TestHarness(App(Parent()))

    try:
        assert log == ["effect:a:0"]

        log.clear()
        parent_signals[0].set("b")
        harness.turn()

        assert log == ["effect:b:0", "unmount:a", "dispose:a"]
        child_a_signal = signals[0]
        child_b_signal = signals[1]

        log.clear()
        child_a_signal.set(1)
        harness.turn()
        assert log == []

        child_b_signal.set(2)
        harness.turn()
        assert log == ["effect:b:2"]

        log.clear()
        parent_signals[0].set("none")
        harness.turn()

        assert log == ["unmount:b", "dispose:b"]
        assert harness.node_tree.children[0].children == ()
        assert harness.counters.builds == 3

        log.clear()
        child_b_signal.set(3)
        harness.turn()
        assert log == []
    finally:
        harness.close()


def test_reconcile_failures_complete_teardown_attach_cleanup_errors_and_skip_frames():
    # Failed mount: teardown still disposes state and attaches cleanup errors as notes.
    mount_log = []

    class BadMountState(State):
        def dispose(self):
            mount_log.append("mount_state.dispose")
            raise RuntimeError("mount cleanup boom")

    class BadMount(Composite):
        def create_state(self):
            return BadMountState()

        def compose(self, state):
            yield Box()

        def on_mount(self):
            raise ValueError("mount boom")

    with pytest.raises(ValueError, match="mount boom") as mount_error:
        TestHarness(App(BadMount()))

    assert mount_log == ["mount_state.dispose"]
    assert any("mount cleanup boom" in note for note in mount_error.value.__notes__)

    # Failed update: teardown disposes the surviving state and chains cleanup errors.
    update_log = []
    update_signals = []

    class BadUpdateState(State):
        def dispose(self):
            update_log.append("update_state.dispose")
            raise RuntimeError("update cleanup boom")

    @dataclass(frozen=True, slots=True)
    class UpdateChild(Composite):
        label: str = "a"

        def create_state(self):
            return BadUpdateState()

        def compose(self, state):
            yield Box()

        def on_update(self, prev):
            update_log.append(f"update:{prev.label}->{self.label}")
            raise ValueError("update boom")

    class UpdateParent(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            update_signals.append(state.label)
            return state

        def compose(self, state):
            yield Box(UpdateChild(label=state.label.value))

    update_harness = TestHarness(App(UpdateParent()))
    try:
        update_signals[0].set("b")
        with pytest.raises(ValueError, match="update boom") as update_error:
            update_harness.turn()

        assert update_log == ["update:a->b", "update_state.dispose"]
        assert isinstance(update_error.value.__cause__, RuntimeError)
        assert "update cleanup boom" in str(update_error.value.__cause__)
        assert update_harness.counters.frames == 0
        assert update_harness.renderer.frame_count == 0
        assert update_harness.node_tree is None
    finally:
        update_harness.close()

    # Failed removal: all cleanup runs and cleanup errors stay attached to the first error.
    removal_log = []
    removal_signals = []

    class BadRemovalState(State):
        def dispose(self):
            removal_log.append("removal_state.dispose")
            raise RuntimeError("removal cleanup boom")

    class RemovalChild(Composite):
        def create_state(self):
            return BadRemovalState()

        def compose(self, state):
            yield Box()

        def on_unmount(self):
            removal_log.append("removal_child.unmount")
            raise ValueError("removal boom")

    class RemovalParent(Composite):
        def create_state(self):
            state = State()
            state.show = Signal(True)
            removal_signals.append(state.show)
            return state

        def compose(self, state):
            if state.show.value:
                yield Box(RemovalChild())
            else:
                yield Box()

    removal_harness = TestHarness(App(RemovalParent()))
    try:
        removal_signals[0].set(False)
        with pytest.raises(ValueError, match="removal boom") as removal_error:
            removal_harness.turn()

        assert removal_log == ["removal_child.unmount", "removal_state.dispose"]
        assert any(
            "additional teardown error" in note and "removal cleanup boom" in note
            for note in removal_error.value.__notes__
        )
        assert removal_harness.counters.frames == 0
        assert removal_harness.renderer.frame_count == 0
        assert removal_harness.node_tree is None
    finally:
        removal_harness.close()


@pytest.mark.parametrize("method_name", ["commit_boundary", "run_frame"])
def test_failed_type_replacement_preserves_old_node_for_runtime_reuse(method_name):
    signals = []
    child_states = []
    child_effect_runs = []

    @dataclass(frozen=True, slots=True)
    class Child(Composite):
        value: int = 0

        def create_state(self):
            state = State()
            state.value_signal = Signal(0)
            state.effect(lambda: child_effect_runs.append(state.value_signal.value))
            child_states.append(state)
            return state

        def compose(self, state):
            if state.value_signal.value:
                yield Box(Box())
            else:
                yield Box()

    class BadChild(Composite):
        def create_state(self):
            return object()

        def compose(self, state):
            yield Box()

    class Root(Composite):
        def create_state(self):
            state = State()
            state.kind = Signal("child")
            signals.append(state.kind)
            return state

        def compose(self, state):
            if state.kind.value == "bad":
                yield Box(BadChild())
            else:
                yield Box(Child())

    runtime = Runtime(
        platform=FakePlatformBackend(),
        renderer=RecordingRendererBackend(),
        text_measurer=None,
    )
    runtime.mount(Root())
    initial = runtime.node_snapshot()
    assert initial is not None
    assert isinstance(initial.children[0].children[0].widget, Child)
    assert len(child_states) == 1
    original_state = child_states[0]

    signals[0].set("bad")
    with pytest.raises(TypeError, match="create_state"):
        getattr(runtime, method_name)()

    after_failure = runtime.node_snapshot()
    assert after_failure is not None
    child_snapshot = after_failure.children[0].children[0]
    assert child_snapshot.kind == "composite"
    assert isinstance(child_snapshot.widget, Child)
    assert child_snapshot.children[0].children == ()
    assert len(child_states) == 1
    original_state.value_signal.set(1)
    with batch():
        pass
    assert child_effect_runs == [0, 1]
    after_rebuild = runtime.node_snapshot()
    assert after_rebuild is not None
    rebuilt_child = after_rebuild.children[0].children[0]
    assert isinstance(rebuilt_child.widget, Child)
    assert len(rebuilt_child.children[0].children) == 1

    signals[0].set("child")
    getattr(runtime, method_name)()

    after_recovery = runtime.node_snapshot()
    assert after_recovery is not None
    recovered_child = after_recovery.children[0].children[0]
    assert isinstance(recovered_child.widget, Child)
    assert len(recovered_child.children[0].children) == 1
    assert len(child_states) == 1
    assert child_states[0] is original_state


@pytest.mark.parametrize("method_name", ["commit_boundary", "run_frame"])
def test_mount_hook_failure_tears_down_runtime_root(method_name):
    mount_log = []
    signals = []

    class BadMount(Composite):
        def create_state(self):
            return State()

        def compose(self, state):
            yield Box()

        def on_mount(self):
            mount_log.append("bad_mount")
            raise ValueError("mount boom")

        def on_unmount(self):
            mount_log.append("bad_unmount")

    class GoodMount(Composite):
        def create_state(self):
            return State()

        def compose(self, state):
            yield Box()

        def on_mount(self):
            mount_log.append("good_mount")

    class Root(Composite):
        def create_state(self):
            state = State()
            state.kind = Signal("initial")
            signals.append(state.kind)
            return state

        def compose(self, state):
            if state.kind.value == "bad":
                yield Box(BadMount(), GoodMount())
            else:
                yield Box()

    runtime = Runtime(
        platform=FakePlatformBackend(),
        renderer=RecordingRendererBackend(),
        text_measurer=None,
    )
    runtime.mount(Root())

    signals[0].set("bad")
    with pytest.raises(ValueError, match="mount boom"):
        getattr(runtime, method_name)()

    assert mount_log == ["bad_mount", "bad_unmount"]
    assert runtime.node_snapshot() is None
