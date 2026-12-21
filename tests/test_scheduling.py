"""Public harness assertions for frame scheduling, deadlines, and coalescing."""

from __future__ import annotations

import pytest

from quippy import App
from quippy.platform.events import CloseEvent
from quippy.reactive import Signal
from quippy.style import Color, SurfaceStyle
from quippy.testing import TestHarness
from quippy.widgets import Box, Composite, State

pytestmark = pytest.mark.harness


def _color_root(signals: list[Signal[Color]]) -> Composite:
    class Root(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            yield Box(style=SurfaceStyle(fill=state.color.value))

    return Root()


def test_scheduled_deadlines_and_callback_deltas_are_exact():
    signals: list[Signal[Color]] = []
    harness = TestHarness(App(_color_root(signals)))
    try:
        harness.turn()
        assert harness.deadline_requests == ()
        assert harness.nearest_deadline is None
        assert harness.frame_deadline is None

        ticks = []

        def tick(now, delta):
            ticks.append((now, delta))
            if len(ticks) == 1:
                signals[0].set(Color(0.0, 1.0, 0.0, 1.0))
                return 10.0
            signals[0].set(Color(0.0, 0.0, 1.0, 1.0))
            return None

        harness.set_frame_callback(tick)
        harness.schedule_frame(5.0)
        assert harness.deadline_requests == (5.0,)
        assert harness.nearest_deadline == 5.0
        assert harness.frame_deadline == 5.0

        frames_before = harness.counters.frames
        presents_before = harness.counters.presents
        harness.turn()
        assert ticks == []
        assert harness.counters.frames == frames_before
        assert harness.counters.presents == presents_before
        assert harness.platform.would_block_records[-1] == {"time": 0.0, "deadline": 5.0}

        harness.set_time(5.0)
        harness.turn()
        assert ticks == [(5.0, 0.0)]
        assert harness.deadline_requests == (5.0, 10.0)
        assert harness.nearest_deadline == 10.0
        assert harness.counters.frames == frames_before + 1
        assert harness.counters.presents == presents_before + 1
        assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)
        assert harness.platform.would_block_records[-1] == {"time": 5.0, "deadline": 10.0}

        harness.set_time(16.0)
        harness.turn()
        assert ticks == [(5.0, 0.0), (16.0, 11.0)]
        assert harness.deadline_requests == (5.0, 10.0, None)
        assert harness.nearest_deadline is None
        assert harness.counters.frames == frames_before + 2
        assert harness.counters.presents == presents_before + 2
        assert harness.last_display_list[0].color == Color(0.0, 0.0, 1.0, 1.0)
        assert harness.platform.would_block_records[-1] == {"time": 16.0, "deadline": None}
    finally:
        harness.close()


def test_request_frame_coalesces_and_runs_one_paint_only_frame():
    signals: list[Signal[Color]] = []
    harness = TestHarness(App(_color_root(signals)))
    try:
        harness.turn()
        before = harness.counters

        harness.request_frame()
        harness.request_frame()
        harness.turn()

        assert harness.counters.frames == before.frames + 1
        assert harness.counters.presents == before.presents + 1
        assert harness.counters.paint_passes == before.paint_passes + 1
        assert harness.counters.layout_passes == before.layout_passes
        assert not harness.frame_due
        assert harness.deadline_requests == ()
        assert harness.nearest_deadline is None
    finally:
        harness.close()


def test_idle_turn_creates_no_frames_presents_or_deadline_requests():
    signals: list[Signal[Color]] = []
    harness = TestHarness(App(_color_root(signals)))
    try:
        harness.turn()
        before = harness.counters
        renderer_calls = len(harness.renderer.lifecycle)
        would_block_count = harness.platform.would_block_count

        harness.turn()

        assert harness.counters.frames == before.frames
        assert harness.counters.presents == before.presents
        assert harness.counters.paint_passes == before.paint_passes
        assert harness.counters.layout_passes == before.layout_passes
        assert len(harness.renderer.lifecycle) == renderer_calls
        assert harness.deadline_requests == ()
        assert harness.platform.nearest_deadline is None
        assert harness.platform.would_block_count == would_block_count + 1
        assert harness.platform.would_block_records[-1] == {"time": 0.0, "deadline": None}
    finally:
        harness.close()


def test_shutdown_clears_pending_deadline_and_syncs_none_to_platform():
    harness = TestHarness(App(_color_root([])))
    try:
        harness.turn()
        harness.schedule_frame(5.0)
        assert harness.deadline_requests == (5.0,)
        assert harness.nearest_deadline == 5.0

        harness.queue_event(CloseEvent())
        harness.turn()

        assert harness.app.closing
        assert harness.frame_deadline is None
        assert harness.nearest_deadline is None
        assert harness.deadline_requests == (5.0, None)
        assert harness.platform.nearest_deadline is None
        assert harness.platform.lifecycle[-1] == "destroy"
    finally:
        harness.close()


def test_events_posts_and_frame_requests_coalesce_into_one_frame():
    signals: list[Signal[Color]] = []
    harness = TestHarness(App(_color_root(signals)))
    try:
        harness.turn()
        before = harness.counters

        harness.queue_event(lambda: signals[0].set(Color(0.0, 1.0, 0.0, 1.0)))
        harness.queue_event(lambda: signals[0].set(Color(0.0, 0.0, 1.0, 1.0)))
        harness.post(lambda: signals[0].set(Color(0.25, 0.25, 0.25, 1.0)))
        harness.request_frame()
        harness.turn()

        assert harness.counters.frames == before.frames + 1
        assert harness.counters.presents == before.presents + 1
        assert harness.counters.paint_passes == before.paint_passes + 1
        assert harness.counters.layout_passes == before.layout_passes
        assert harness.last_display_list[0].color == Color(0.25, 0.25, 0.25, 1.0)
        assert harness.deadline_requests == ()
    finally:
        harness.close()


@pytest.mark.parametrize(
    ("deadline", "error"),
    [
        (True, TypeError),
        ("5", TypeError),
        (float("inf"), ValueError),
        (float("nan"), ValueError),
    ],
)
def test_schedule_frame_validates_deadline_and_preserves_previous(deadline, error):
    harness = TestHarness(App(_color_root([])))
    try:
        harness.turn()
        harness.schedule_frame(5.0)

        with pytest.raises(error):
            harness.schedule_frame(deadline)

        assert harness.nearest_deadline == 5.0
        assert harness.frame_deadline == 5.0
        assert harness.deadline_requests == (5.0,)
    finally:
        harness.close()


def test_frame_callback_must_be_callable_or_none_and_can_be_cleared():
    harness = TestHarness(App(_color_root([])))
    try:
        harness.turn()

        with pytest.raises(TypeError, match="frame callback"):
            harness.set_frame_callback(42)

        harness.set_frame_callback(lambda now, delta: None)
        harness.set_frame_callback(None)
        harness.schedule_frame(5.0)
        harness.set_time(5.0)
        harness.turn()
        assert harness.deadline_requests == (5.0, None)
        assert harness.nearest_deadline is None
    finally:
        harness.close()
