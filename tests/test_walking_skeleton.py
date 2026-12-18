"""End-to-end harness tests for the Composite/Signal/Box walking skeleton."""

import pytest

pytestmark = pytest.mark.harness


def _root_widget(color_signal_ref):
    from quippy import Box, Color, Composite, State, Signal, SurfaceStyle

    class ColorBox(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            color_signal_ref.append(state.color)
            return state

        def compose(self, state):
            yield Box(style=SurfaceStyle(fill=state.color.value))

    return ColorBox()


def test_composite_signal_box_produces_one_fill_after_measure_place_paint():
    from quippy import App, Fill
    from quippy.geometry import Rect
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_root_widget(signals)))
    assert harness.counters.turns == 0

    harness.turn()

    assert harness.counters.turns == 1
    assert harness.counters.frames == 1
    assert harness.counters.presents == 1
    assert harness.counters.layout_passes == 1
    assert harness.counters.paint_passes == 1
    assert harness.counters.builds == 1
    assert harness.counters.rebuilds == 0
    assert harness.counters.measure_calls >= 1
    assert harness.platform.lifecycle[:2] == ["create", "show"]
    assert harness.renderer.frame_count == 1
    assert harness.renderer.present_count == 1

    display_list = harness.last_display_list
    assert harness.current_display_list == display_list
    assert harness.renderer.display_lists[-1] == display_list
    assert len(display_list) == 1
    fill = display_list[0]
    assert isinstance(fill, Fill)
    assert fill.rect == Rect(0.0, 0.0, 800.0, 600.0)
    assert fill.color.r == 1.0
    assert fill.color.g == 0.0
    assert fill.color.b == 0.0
    assert fill.color.a == 1.0

    tree = harness.node_tree
    assert tree.kind == "composite"
    assert len(tree.children) == 1
    assert tree.children[0].kind == "layout"
    assert tree.children[0].size.width == 800.0
    assert tree.children[0].size.height == 600.0
    with pytest.raises(Exception):
        tree.size = tree.size


def test_signal_write_rebuilds_only_subscriber_once_and_updates_fill():
    from quippy import App, Box, Color, Composite, State, Signal, SurfaceStyle
    from quippy.testing import TestHarness

    observed_builds = []
    static_builds = []
    signals = []

    class Observed(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            observed_builds.append("build")
            yield Box(style=SurfaceStyle(fill=state.color.value))

    class Static(Composite):
        def compose(self, state):
            static_builds.append("build")
            yield Box(style=SurfaceStyle(fill=Color(0.0, 0.0, 1.0, 1.0)))

    class Root(Composite):
        def compose(self, state):
            yield Box(Observed(), Static())

    harness = TestHarness(App(Root()))
    harness.turn()

    assert observed_builds == ["build"]
    assert static_builds == ["build"]
    before = harness.counters
    assert before.frames == 1
    assert before.presents == 1
    assert before.rebuilds == 0

    green = Color(0.0, 1.0, 0.0, 1.0)
    signals[0].set(green)
    assert harness.counters.frames == before.frames

    harness.turn()

    after = harness.counters
    assert after.turns == before.turns + 1
    assert after.frames == before.frames + 1
    assert after.presents == before.presents + 1
    assert after.paint_passes == before.paint_passes + 1
    assert after.layout_passes == before.layout_passes
    assert after.builds == before.builds
    assert after.rebuilds == before.rebuilds + 1
    assert observed_builds == ["build", "build"]
    assert len(observed_builds) == 2
    assert static_builds == ["build"]

    display_list = harness.last_display_list
    assert display_list == harness.current_display_list
    assert harness.renderer.display_lists[-1] == display_list
    assert len(display_list) == 2
    assert display_list[0].color == green
    assert display_list[1].color == Color(0.0, 0.0, 1.0, 1.0)

    purple = Color(0.5, 0.0, 0.5, 1.0)
    signals[0].value = green
    signals[0].set(purple)
    signals[0].set(Color(0.25, 0.25, 0.25, 1.0))
    harness.turn()
    assert observed_builds == ["build", "build", "build"]
    assert static_builds == ["build"]
    assert harness.counters.frames == after.frames + 1
    assert harness.last_display_list[0].color == Color(0.25, 0.25, 0.25, 1.0)


def test_turn_processes_events_then_posted_callbacks_then_one_frame():
    from quippy import App, Box, Color, Composite, State, Signal, SurfaceStyle
    from quippy.testing import TestHarness

    log = []
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            yield Box(style=SurfaceStyle(fill=state.color.value))

    harness = TestHarness(App(Root()))
    harness.turn()
    frames_before = harness.counters.frames

    harness.queue_event(lambda: log.append("event"))
    harness.post(lambda: (log.append("post"), signals[0].set(Color(0.0, 1.0, 0.0, 1.0))))
    harness.queue_event(lambda: log.append("event-2"))
    harness.turn()

    assert log == ["event", "event-2", "post"]
    assert harness.counters.frames == frames_before + 1
    assert harness.counters.rebuilds == 1
    assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)


def test_idle_turn_does_no_work_and_records_would_block():
    from quippy import App
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_root_widget(signals)))
    harness.turn()

    before = harness.counters
    renderer_calls_before = len(harness.renderer.lifecycle)
    display_list_before = harness.last_display_list
    deadline_requests_before = len(harness.platform.deadline_requests)
    would_block_before = harness.platform.would_block_count

    harness.turn()

    after = harness.counters
    assert after.turns == before.turns + 1
    assert after.frames == before.frames
    assert after.presents == before.presents
    assert after.layout_passes == before.layout_passes
    assert after.paint_passes == before.paint_passes
    assert after.builds == before.builds
    assert after.rebuilds == before.rebuilds
    assert after.measure_calls == before.measure_calls
    assert len(harness.renderer.lifecycle) == renderer_calls_before
    assert harness.last_display_list == display_list_before
    assert harness.platform.nearest_deadline is None
    assert len(harness.platform.deadline_requests) == deadline_requests_before
    assert harness.platform.would_block_count == would_block_before + 1
    assert harness.platform.would_block_records[-1]["deadline"] is None


def test_same_type_composite_prop_change_recomposes():
    from dataclasses import dataclass

    from quippy import App, Box, Color, Composite, Signal, State, SurfaceStyle
    from quippy.testing import TestHarness

    signals = []

    @dataclass(frozen=True, slots=True)
    class Child(Composite):
        label: str = "a"

        def compose(self, state):
            color = (
                Color(1.0, 0.0, 0.0, 1.0)
                if self.label == "a"
                else Color(0.0, 1.0, 0.0, 1.0)
            )
            yield Box(style=SurfaceStyle(fill=color))

    class Parent(Composite):
        def create_state(self):
            state = State()
            state.label = Signal("a")
            signals.append(state.label)
            return state

        def compose(self, state):
            yield Child(label=state.label.value)

    harness = TestHarness(App(Parent()))
    harness.turn()
    assert harness.last_display_list[0].color == Color(1.0, 0.0, 0.0, 1.0)

    signals[0].set("b")
    harness.turn()

    assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)
    assert harness.counters.frames == 2


def test_close_during_turn_stops_dispatch_and_skips_frame():
    from quippy import App
    from quippy.testing import TestHarness

    log = []
    harness = TestHarness(App(_root_widget([])))
    harness.turn()
    frames_before = harness.counters.frames

    harness.queue_event(lambda: harness.app.close())
    harness.queue_event(lambda: log.append("event-after-close"))
    harness.post(lambda: log.append("post"))
    harness.turn()

    assert log == []
    assert harness.app.closing
    assert harness.counters.frames == frames_before
    assert "close" in harness.renderer.lifecycle
    assert harness.platform.lifecycle[-1] == "destroy"


def test_shutdown_destroys_window_even_if_renderer_close_fails():
    from quippy import App
    from quippy.testing import RecordingRendererBackend, TestHarness

    class FailingCloseRenderer(RecordingRendererBackend):
        def close(self):
            super().close()
            raise RuntimeError("close failed")

    harness = TestHarness(
        App(_root_widget([]), renderer=FailingCloseRenderer())
    )
    harness.turn()

    with pytest.raises(RuntimeError, match="close failed"):
        harness.close()
    assert harness.platform.lifecycle[-1] == "destroy"
