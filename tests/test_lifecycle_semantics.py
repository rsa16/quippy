"""Tests for component state, lifecycle hooks, leaf signals, and semantics."""

from dataclasses import FrozenInstanceError, dataclass

import pytest

pytestmark = pytest.mark.harness


def test_state_is_created_once_survives_prop_updates_and_disposes_tracked_effects():
    from quippy import App, Box, Composite, Signal, State, flush_effects
    from quippy.testing import TestHarness

    create_count = 0
    child_states = []
    child_signals = []
    parent_signals = []
    effect_runs = []
    prop_builds = []

    @dataclass(frozen=True, slots=True)
    class Child(Composite):
        label: str = "a"

        def create_state(self):
            nonlocal create_count
            create_count += 1

            state = State()
            state.counter = Signal(0)
            state.effect(lambda: effect_runs.append(state.counter.value))
            child_states.append(state)
            child_signals.append(state.counter)

            return state

        def compose(self, state):
            prop_builds.append(self.label)
            yield Box()

        def on_update(self, prev):

            if prev.label != self.label:
                child_states[-1].counter.set(child_states[-1].counter.value + 1)

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            parent_signals.append(state.label)

            return state

        def compose(self, state):
            yield Box(Child(label=state.label.value))

    harness = TestHarness(App(Parent()))

    try:
        harness.turn()
        assert create_count == 1
        original_state = child_states[0]
        assert effect_runs == [0]

        child_signals[0].set(5)
        harness.turn()
        assert create_count == 1
        assert child_states[0] is original_state
        assert original_state.counter.value == 5

        # Rebuild child by changing its prop; state identity survives.
        parent_signals[0].set("b")
        harness.turn()
        assert create_count == 1
        assert child_states[0] is original_state
        assert prop_builds == ["a", "b"]
        assert effect_runs[-1] == 6  # on_update wrote the surviving signal

        # Shutdown disposes the state's tracked effect.
        harness.close()
        before = list(effect_runs)

        child_signals[0].set(99)
        flush_effects()
        assert effect_runs == before
    finally:
        harness.close()


def test_type_replacement_and_removal_dispose_state_and_tracked_effects():
    from quippy import App, Box, Composite, Signal, State, flush_effects
    from quippy.testing import TestHarness

    disposed = []
    signals = []
    effect_runs = []
    parent_signals = []

    class ManagedState(State):
        def __init__(self, name):
            super().__init__()
            self.name = name

        def dispose(self):
            disposed.append(self.name)
            super().dispose()

    class Child(Composite):
        def create_state(self):
            state = ManagedState("child")
            state.value = Signal(0)
            state.effect(lambda: effect_runs.append(("child", state.value.value)))
            signals.append(state.value)

            return state

        def compose(self, state):
            yield Box()

    class Other(Composite):
        def create_state(self):
            state = ManagedState("other")
            state.value = Signal(0)
            state.effect(lambda: effect_runs.append(("other", state.value.value)))
            signals.append(state.value)

            return state

        def compose(self, state):
            yield Box()

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.mode = Signal("child")
            parent_signals.append(state.mode)
            return state

        def compose(self, state):
            mode = state.mode.value

            if mode == "child":
                yield Box(Child())
            elif mode == "other":
                yield Box(Other())
            else:
                yield Box()

    harness = TestHarness(App(Parent()))

    try:
        harness.turn()
        assert effect_runs == [("child", 0)]

        # Type replacement disposes the old state and its effect.
        parent_signals[0].set("other")
        harness.turn()
        assert "child" in disposed

        child_signal = signals[0]

        child_signal.set(1)
        flush_effects()
        assert effect_runs == [("child", 0), ("other", 0)]

        # Removal disposes the replacement state too.
        other_signal = signals[1]
        parent_signals[0].set("none")
        harness.turn()
        assert "other" in disposed

        before = list(effect_runs)

        other_signal.set(2)
        flush_effects()
        assert effect_runs == before
    finally:
        harness.close()


def test_lifecycle_order_mount_update_unmount_and_hook_writes():
    from quippy import App, Box, Composite, Leaf, Signal, State
    from quippy.geometry import Size
    from quippy.testing import TestHarness

    log = []
    parent_signals = []
    effect_runs = []

    @dataclass(frozen=True, slots=True)
    class ProbeLeaf(Leaf):
        name: str = "leaf"

        def measure(self, ctx):
            log.append(f"measure:{self.name}")
            return Size(1.0, 1.0)

    class HookChild(Composite):
        def compose(self, state):
            log.append("child_build")
            yield ProbeLeaf(name="child-leaf")

        def on_mount(self):
            log.append("child_mount")

        def on_unmount(self):
            log.append("child_unmount")

    @dataclass(frozen=True, slots=True)
    class HookParent(Composite):
        label: str = "a"

        def compose(self, state):
            log.append(f"parent_build:{self.label}")
            yield Box(HookChild())

        def on_mount(self):
            log.append("parent_mount")

        def on_update(self, prev):
            log.append(f"parent_update:{prev.label}->{self.label}")

        def on_unmount(self):
            log.append("parent_unmount")

    class Host(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            parent_signals.append(state.label)
            return state

        def compose(self, state):
            yield Box(HookParent(label=state.label.value))

    harness = TestHarness(App(Host()))

    try:
        assert log == [
            "parent_build:a",
            "child_build",
            "parent_mount",
            "child_mount",
        ]
        log.clear()
        harness.turn()
        assert log == ["measure:child-leaf"]

        # Same-type prop update runs on_update before synchronous recompose.
        log.clear()
        parent_signals[0].set("b")
        harness.turn()
        assert log[:2] == ["parent_update:a->b", "parent_build:b"]

        # Unmount is children-first.
        log.clear()
        harness.close()
        assert log.index("child_unmount") < log.index("parent_unmount")
    finally:
        harness.close()

    # Hook writes enqueue normally and never re-enter synchronously.
    hook_signals = []

    class WritingHook(Composite):
        def create_state(self):
            state = State()
            state.value = Signal(0)
            state.effect(lambda: effect_runs.append(state.value.value))
            hook_signals.append(state.value)

            return state

        def compose(self, state):
            yield Box()

        def on_mount(self):
            effect_runs.append("in-mount")
            hook_signals[0].set(1)
            effect_runs.append("after-set")

    h3 = TestHarness(App(WritingHook()))

    try:
        assert effect_runs == [0, "in-mount", "after-set"]
        h3.turn()
        assert effect_runs == [0, "in-mount", "after-set", 1]
    finally:
        h3.close()


def test_hook_exceptions_are_fatal_but_teardown_and_disposal_complete():
    from quippy import App, Box, Composite, Signal, State, flush_effects
    from quippy.testing import TestHarness

    disposed = []
    unmount_runs = []
    child_signals = []
    parent_signals = []

    class BadUnmountState(State):
        def dispose(self):
            disposed.append("bad-state")
            super().dispose()

    class Child(Composite):
        def create_state(self):
            state = BadUnmountState()
            state.value = Signal(0)
            child_signals.append(state.value)
            state.effect(lambda: unmount_runs.append(state.value.value))

            return state

        def compose(self, state):
            yield Box()

        def on_unmount(self):
            unmount_runs.append("unmount")
            raise RuntimeError("unmount boom")

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.toggle = Signal(0)
            parent_signals.append(state.toggle)
            return state

        def compose(self, state):
            if state.toggle.value == 0:
                yield Box(Child())
            else:
                yield Box()

        def on_unmount(self):
            unmount_runs.append("parent-unmount")

    harness = TestHarness(App(Parent()))

    try:
        harness.turn()

        parent_signals[0].set(1)

        with pytest.raises(RuntimeError, match="unmount boom"):
            harness.turn()

        # Removed child's on_unmount ran, then dispose still completed.
        assert "unmount" in unmount_runs
        assert "bad-state" in disposed
        before = list(unmount_runs)
        child_signals[0].set(9)
        flush_effects()
        assert unmount_runs == before
    finally:
        try:
            harness.close()
        except RuntimeError:
            pass

    # Failing on_mount still disposes the whole partially mounted tree.
    mount_disposed = []

    class BadMountState(State):
        def __init__(self, name):
            super().__init__()
            self.name = name

        def dispose(self):
            mount_disposed.append(self.name)
            super().dispose()

    class MountChild(Composite):
        def create_state(self):
            return BadMountState("child")

        def compose(self, state):
            yield Box()

        def on_mount(self):
            raise ValueError("mount boom")

    class MountRoot(Composite):
        def create_state(self):
            return BadMountState("root")

        def compose(self, state):
            yield Box(MountChild())

    with pytest.raises(ValueError, match="mount boom"):
        TestHarness(App(MountRoot()))

    assert set(mount_disposed) == {"root", "child"}

    # A compose failure during initial build disposes state/effects created so far.
    partial_runs = []
    partial_signals = []

    class BadBuild(Composite):
        def create_state(self):
            state = State()
            state.value = Signal(0)
            partial_signals.append(state.value)
            state.effect(lambda: partial_runs.append(state.value.value))

            return state

        def compose(self, state):
            raise ValueError("compose boom")

    with pytest.raises(ValueError, match="compose boom"):
        TestHarness(App(BadBuild()))

    assert partial_runs == [0]

    partial_signals[0].set(1)
    flush_effects()
    assert partial_runs == [0]


def test_leaf_rejects_signal_values_at_construction():
    from quippy import Box, Leaf, Signal
    from quippy.geometry import Size

    @dataclass(frozen=True, slots=True)
    class Label(Leaf):
        text: str = ""

        def measure(self, ctx):
            return Size(1.0, 1.0)

    assert Label(text="ok").text == "ok"

    with pytest.raises(TypeError):
        Label(text=Signal("nope"))

    with pytest.raises(TypeError):
        Box(style=Signal("nope"))

    with pytest.raises(TypeError):
        Box(hit_slop=Signal(1.0))


def test_semantics_value_and_parallel_tree_prune_and_snapshot():
    from quippy import App, Box, Semantics, SemanticsRole
    from quippy.testing import TestHarness

    semantics = Semantics(
        role=SemanticsRole.BUTTON,
        label="Play",
        value="on",
        hint="Starts playback",
        enabled=False,
        selected=True,
    )

    assert semantics.role is SemanticsRole.BUTTON
    assert semantics.label == "Play"
    assert semantics.value == "on"
    assert semantics.hint == "Starts playback"
    assert semantics.enabled is False
    assert semantics.selected is True
    assert not hasattr(semantics, "__dict__")

    with pytest.raises(FrozenInstanceError):
        semantics.label = "Other"

    root = Box(
        Box(
            Box(semantics=Semantics(label="pruned-descendant")),
            semantics=Semantics(role=SemanticsRole.BUTTON, label="Outer"),
        ),
        Box(
            Box(semantics=Semantics(role=SemanticsRole.TEXT, label="Hello")),
            Box(semantics=Semantics(role=SemanticsRole.IMAGE, label="Logo", selected=True)),
        ),
    )
    harness = TestHarness(App(root))

    try:
        harness.turn()

        tree = harness.semantics_tree

        assert tree is not None
        assert tree.root is not None
        assert tree.root.role is SemanticsRole.NONE
        assert len(tree.root.children) == 2

        outer = tree.root.children[0]

        assert outer.role is SemanticsRole.BUTTON
        assert outer.label == "Outer"
        assert outer.children == ()

        group = tree.root.children[1]

        assert group.role is SemanticsRole.NONE
        assert [child.label for child in group.children] == ["Hello", "Logo"]
        assert group.children[1].selected is True

        from quippy import SemanticsNode, SemanticsTree

        with pytest.raises(TypeError):
            SemanticsNode(role="button")

        with pytest.raises(TypeError):
            SemanticsNode(children=[object()])

        with pytest.raises(TypeError):
            SemanticsTree(root="nope")
    finally:
        harness.close()


def test_composite_base_field_change_installs_new_spec_without_layout():
    from quippy import App, Box, Composite, Signal, State
    from quippy.testing import TestHarness

    signals = []

    class Child(Composite):
        def compose(self, state):
            yield Box()

    class Root(Composite):
        def create_state(self):
            state = State()
            state.step = Signal(0)
            signals.append(state.step)

            return state

        def compose(self, state):
            step = state.step.value

            yield Box(
                Child(
                    behaviors=("a",) if step == 0 else ("b",),
                    hit_slop=0.0 if step == 0 else 2.0,
                )
            )

    harness = TestHarness(App(Root()))

    try:
        harness.turn()

        before = harness.counters

        signals[0].set(1)
        harness.turn()

        child = harness.node_tree.children[0].children[0]

        assert child.widget.behaviors == ("b",)
        assert child.widget.hit_slop == 2.0
        assert harness.counters.layout_passes == before.layout_passes
        assert harness.counters.paint_passes == before.paint_passes
    finally:
        harness.close()


def test_measure_affecting_style_projection_relayouts_only_for_projection_change():
    from quippy import App, Composite, Leaf, Signal, State, Style
    from quippy.geometry import Size
    from quippy.testing import TestHarness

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

        assert harness.counters.layout_passes == 1
        assert harness.counters.paint_passes == 1

        signals[0].set(MetricStyle(size=1.0, color="blue"))
        harness.turn()

        assert harness.counters.layout_passes == 1
        assert harness.counters.paint_passes == 2

        signals[0].set(MetricStyle(size=2.0, color="blue"))
        harness.turn()

        assert harness.counters.layout_passes == 2
        assert harness.counters.paint_passes == 3
    finally:
        harness.close()


def test_semantics_only_change_marks_semantics_and_paint_with_zero_layout_passes():
    from quippy import App, Box, Composite, Semantics, SemanticsRole, Signal, State
    from quippy.testing import TestHarness

    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.semantic = Signal(Semantics(role=SemanticsRole.BUTTON, label="Off"))
            signals.append(state.semantic)

            return state

        def compose(self, state):
            yield Box(semantics=state.semantic.value)

    harness = TestHarness(App(Root()))

    try:
        harness.turn()

        before = harness.counters

        assert before.layout_passes == 1
        assert before.paint_passes == 1
        assert harness.semantics_tree.root.children[0].label == "Off"

        signals[0].set(Semantics(role=SemanticsRole.BUTTON, label="On"))
        harness.turn()

        after = harness.counters

        assert after.layout_passes == before.layout_passes
        assert after.paint_passes == before.paint_passes + 1
        assert after.frames == before.frames + 1
        assert harness.semantics_tree.root.children[0].label == "On"
        assert harness.semantics_tree.root.children[0].role is SemanticsRole.BUTTON
    finally:
        harness.close()
