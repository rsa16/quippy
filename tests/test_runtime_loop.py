"""Tests for the runtime loop, frames, posting, close, and teardown order."""

from __future__ import annotations

import threading

import pytest

pytestmark = pytest.mark.harness


def _color_root(signals, builds=None):
    from quippy import Box, Color, Composite, Signal, State, SurfaceStyle

    class Root(Composite):
        def create_state(self):
            state = State()
            state.color = Signal(Color(1.0, 0.0, 0.0, 1.0))
            signals.append(state.color)
            return state

        def compose(self, state):
            if builds is not None:
                builds.append("build")
            yield Box(style=SurfaceStyle(fill=state.color.value))

    return Root()


def test_run_mounts_initial_commit_blocks_until_close_and_cannot_restart():
    from quippy import App
    from quippy.testing import CloseEvent, FakePlatformBackend, RecordingRendererBackend

    order = []

    class OrderPlatform(FakePlatformBackend):
        def create_window(self, **kwargs):
            order.append("window.create")
            super().create_window(**kwargs)

        def show_window(self):
            order.append("window.show")
            super().show_window()

        def destroy_window(self):
            order.append("window.destroy")
            super().destroy_window()

        def wait_for_event(self, deadline=None):
            if not self.has_queued_events():
                self.queue_event(CloseEvent())
            return True

    class OrderRenderer(RecordingRendererBackend):
        def create(self, descriptor, **kwargs):
            order.append("renderer.create")
            super().create(descriptor, **kwargs)

        def render(self, display_list):
            order.append("renderer.render")
            return super().render(display_list)

        def present(self):
            order.append("renderer.present")
            return super().present()

        def close(self):
            order.append("renderer.close")
            super().close()

    builds = []
    platform = OrderPlatform()
    renderer = OrderRenderer()
    app = App(_color_root([], builds), platform=platform, renderer=renderer)

    assert builds == []
    app.run()

    assert builds == ["build"]
    assert renderer.frame_count == 1
    assert renderer.present_count == 1
    assert order.index("renderer.create") < order.index("renderer.render")
    assert order.index("renderer.render") < order.index("renderer.present")
    assert order.index("renderer.present") < order.index("renderer.close")
    assert order.index("renderer.close") < order.index("window.destroy")

    with pytest.raises(RuntimeError, match="cannot be restarted"):
        app.run()


def test_ui_thread_only_apis_and_thread_safe_post_close():
    from quippy import App, State
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    errors = []

    def worker():
        try:
            signals[0].value
        except BaseException as error:
            errors.append(("read", error))
        try:
            signals[0].set(1)
        except BaseException as error:
            errors.append(("write", error))
        try:
            State().dispose()
        except BaseException as error:
            errors.append(("state", error))
        try:
            harness.node_tree
        except BaseException as error:
            errors.append(("runtime", error))
        try:
            harness.frame_deadline
        except BaseException as error:
            errors.append(("deadline", error))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert {name for name, _ in errors} == {"read", "write", "state", "runtime", "deadline"}
    assert all(isinstance(error, AssertionError) for _, error in errors)

    log = []
    payload = object()
    main_ident = threading.get_ident()

    def poster():
        harness.post(lambda obj: log.append(("first", obj, threading.get_ident())), payload)
        harness.post(lambda: log.append(("second", None, threading.get_ident())))

    thread = threading.Thread(target=poster)
    thread.start()
    thread.join()

    assert log == []
    harness.turn()
    assert log == [
        ("first", payload, main_ident),
        ("second", None, main_ident),
    ]
    assert log[0][1] is payload

    harness.post(lambda: log.append(("late", None, main_ident)))
    harness.app.close()
    with pytest.raises(RuntimeError, match="after close"):
        harness.post(lambda: log.append(("rejected", None, main_ident)))

    harness.turn()
    assert [entry[0] for entry in log] == ["first", "second"]


def test_turn_order_mid_turn_work_waits_and_commits_coalesce_into_one_frame():
    from quippy import App, Color
    from quippy.testing import TestHarness

    log = []
    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    before = harness.counters

    def event_one():
        log.append("event-1")
        signals[0].set(Color(0.0, 1.0, 0.0, 1.0))
        harness.queue_event(event_two)
        harness.post(posted)

    def event_two():
        log.append("event-2")
        signals[0].set(Color(0.0, 0.0, 1.0, 1.0))

    def posted():
        log.append("posted")
        signals[0].set(Color(0.5, 0.5, 0.5, 1.0))

    harness.queue_event(event_one)
    harness.turn()

    assert log == ["event-1"]
    assert harness.counters.frames == before.frames + 1
    assert harness.counters.presents == before.presents + 1
    assert harness.counters.paint_passes == before.paint_passes + 1
    assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)

    after_first = harness.counters
    harness.turn()

    assert log == ["event-1", "event-2", "posted"]
    assert harness.counters.frames == after_first.frames + 1
    assert harness.counters.presents == after_first.presents + 1
    assert harness.counters.paint_passes == after_first.paint_passes + 1
    assert harness.last_display_list[0].color == Color(0.5, 0.5, 0.5, 1.0)


def test_harness_deadline_api_drives_frame_callback_and_idles_without_deadline():
    from quippy import App, Color
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    assert harness.nearest_deadline is None

    def tick(now, delta):
        assert now == 5.0
        assert delta == 0.0
        signals[0].set(Color(0.0, 1.0, 0.0, 1.0))
        return None

    harness.set_frame_callback(tick)
    harness.schedule_frame(5.0)
    assert harness.nearest_deadline == 5.0

    before = harness.counters
    harness.turn()
    assert harness.counters.frames == before.frames
    assert harness.platform.would_block_records[-1]["deadline"] == 5.0

    harness.set_time(5.0)
    harness.turn()
    assert harness.counters.frames == before.frames + 1
    assert harness.counters.presents == before.presents + 1
    assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)
    assert harness.nearest_deadline is None

    deadline_requests = len(harness.deadline_requests)
    frames = harness.counters.frames
    harness.turn()
    assert harness.counters.frames == frames
    assert len(harness.deadline_requests) == deadline_requests
    assert harness.nearest_deadline is None


def test_resize_relayouts_and_scale_only_change_repaints_without_layout():
    from quippy import App, Color
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    assert harness.node_tree.children[0].size.width == 800.0
    assert harness.node_tree.children[0].size.height == 600.0

    before = harness.counters
    harness.resize(400, 300)
    harness.turn()

    assert harness.counters.layout_passes == before.layout_passes + 1
    assert harness.counters.paint_passes == before.paint_passes + 1
    assert harness.counters.frames == before.frames + 1
    assert harness.node_tree.children[0].size.width == 400.0
    assert harness.node_tree.children[0].size.height == 300.0
    assert harness.renderer.resize_args[-1] == {
        "width_px": 400,
        "height_px": 300,
        "scale": 1.0,
    }

    after_resize = harness.counters
    harness.set_scale(2.0)
    harness.turn()

    assert harness.counters.layout_passes == after_resize.layout_passes
    assert harness.counters.paint_passes == after_resize.paint_passes + 1
    assert harness.counters.frames == after_resize.frames + 1
    assert harness.last_display_list[0].color == Color(1.0, 0.0, 0.0, 1.0)
    assert harness.renderer.resize_args[-1] == {
        "width_px": 800,
        "height_px": 600,
        "scale": 2.0,
    }

    after_scale = harness.counters
    harness.resize(400, 300, scale=3.0)
    harness.turn()

    assert harness.counters.layout_passes == after_scale.layout_passes
    assert harness.counters.paint_passes == after_scale.paint_passes + 1
    assert harness.counters.frames == after_scale.frames + 1
    assert harness.renderer.resize_args[-1] == {
        "width_px": 1200,
        "height_px": 900,
        "scale": 3.0,
    }


@pytest.mark.parametrize("event", [{"kind": "quit"}, {"kind": "close"}])
def test_quit_and_close_requests_call_app_close(event):
    from quippy import App
    from quippy.testing import TestHarness

    harness = TestHarness(App(_color_root([])))
    harness.turn()
    frames = harness.counters.frames

    harness.queue_event(event)
    harness.turn()

    assert harness.app.closing
    assert harness.counters.frames == frames
    assert harness.renderer.close_count == 1
    assert harness.platform.lifecycle[-1] == "destroy"


def test_fatal_posted_callback_discards_queue_skips_frame_and_chains_teardown():
    from quippy import App, Box, Composite, State
    from quippy.testing import FakePlatformBackend, RecordingRendererBackend, TestHarness

    log = []

    class TrackedState(State):
        def dispose(self):
            log.append("state.dispose")
            super().dispose()

    class Root(Composite):
        def create_state(self):
            return TrackedState()

        def compose(self, state):
            yield Box()

        def on_unmount(self):
            log.append("root.unmount")

    class OrderRenderer(RecordingRendererBackend):
        def render(self, display_list):
            log.append("render")
            return super().render(display_list)

        def present(self):
            log.append("present")
            return super().present()

        def close(self):
            log.append("renderer.close")
            super().close()
            raise RuntimeError("teardown boom")

    class OrderPlatform(FakePlatformBackend):
        def destroy_window(self):
            log.append("window.destroy")
            super().destroy_window()

    harness = TestHarness(App(Root(), platform=OrderPlatform(), renderer=OrderRenderer()))
    harness.turn()
    log.clear()
    frames_before = harness.counters.frames

    def bad_callback():
        log.append("bad")
        raise ValueError("callback boom")

    harness.post(bad_callback)
    harness.post(lambda: log.append("later"))

    with pytest.raises(ValueError, match="callback boom") as raised:
        harness.turn()

    assert raised.value.__cause__ is not None
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert "teardown boom" in str(raised.value.__cause__)
    assert "later" not in log
    assert "render" not in log
    assert "present" not in log
    assert harness.counters.frames == frames_before
    assert log.index("root.unmount") < log.index("state.dispose")
    assert log.index("state.dispose") < log.index("renderer.close")
    assert log.index("renderer.close") < log.index("window.destroy")


def test_signal_write_during_layout_and_paint_is_rejected():
    from dataclasses import dataclass

    from quippy import App, Composite, Leaf, Signal, State
    from quippy.geometry import Size
    from quippy.reactive import paint_scope
    from quippy.testing import TestHarness

    signals = []

    @dataclass(frozen=True, slots=True)
    class BadLeaf(Leaf):
        def measure(self, ctx):
            signals[0].set(1)
            return Size(1.0, 1.0)

    class Root(Composite):
        def create_state(self):
            state = State()
            state.value = Signal(0)
            signals.append(state.value)
            return state

        def compose(self, state):
            return BadLeaf()

    harness = TestHarness(App(Root()))

    with pytest.raises(RuntimeError, match="layout"):
        harness.turn()

    assert harness.app.closing
    assert harness.renderer.close_count == 1
    assert harness.platform.lifecycle[-1] == "destroy"

    signal = Signal(0)
    try:
        with pytest.raises(RuntimeError, match="paint"):
            with paint_scope():
                signal.set(1)
    finally:
        assert signal.value == 0


def test_fatal_event_handler_and_effect_abort_without_presenting():
    from quippy import App, Box, Composite, Signal, State
    from quippy.testing import TestHarness

    log = []
    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    frames = harness.counters.frames

    def bad_event():
        log.append("bad-event")
        raise RuntimeError("handler boom")

    harness.queue_event(bad_event)
    harness.queue_event(lambda: log.append("later-event"))
    harness.post(lambda: log.append("later-post"))

    with pytest.raises(RuntimeError, match="handler boom"):
        harness.turn()

    assert log == ["bad-event"]
    assert harness.counters.frames == frames
    assert harness.renderer.close_count == 1
    assert harness.platform.lifecycle[-1] == "destroy"

    effect_signals = []
    effect_runs = []

    class EffectRoot(Composite):
        def create_state(self):
            state = State()
            state.value = Signal(0)
            effect_signals.append(state.value)

            def sync():
                value = state.value.value
                effect_runs.append(value)
                if value:
                    raise ValueError("effect boom")

            state.effect(sync)
            return state

        def compose(self, state):
            yield Box()

    effect_harness = TestHarness(App(EffectRoot()))
    effect_harness.turn()
    assert effect_runs == [0]
    frames = effect_harness.counters.frames

    effect_signals[0].set(1)
    with pytest.raises(ValueError, match="effect boom"):
        effect_harness.turn()

    assert effect_harness.counters.frames == frames
    assert effect_harness.renderer.close_count == 1
    assert effect_harness.platform.lifecycle[-1] == "destroy"


def test_pending_deadline_is_cleared_on_shutdown():
    from quippy import App
    from quippy.testing import TestHarness

    harness = TestHarness(App(_color_root([])))
    harness.turn()
    harness.schedule_frame(5.0)
    assert harness.nearest_deadline == 5.0

    harness.queue_close()
    harness.turn()

    assert harness.app.closing
    assert harness.frame_deadline is None
    assert harness.nearest_deadline is None
    assert harness.platform.lifecycle[-1] == "destroy"


def test_on_unmount_hooks_run_while_root_is_still_attached():
    from quippy import App, Box, Composite
    from quippy.testing import TestHarness

    holder = {}
    attached = []

    class Root(Composite):
        def compose(self, state):
            yield Box()

        def on_unmount(self):
            attached.append(holder["harness"].node_tree is not None)

    harness = TestHarness(App(Root()))
    holder["harness"] = harness
    harness.turn()
    harness.close()

    assert attached == [True]
    assert harness.node_tree is None


def test_requested_frame_and_callback_rescheduling_are_on_demand():
    from quippy import App, Color
    from quippy.testing import TestHarness

    signals = []
    harness = TestHarness(App(_color_root(signals)))
    harness.turn()
    before = harness.counters

    harness.request_frame()
    assert harness.frame_due
    harness.turn()

    assert harness.counters.frames == before.frames + 1
    assert harness.counters.presents == before.presents + 1
    assert harness.counters.paint_passes == before.paint_passes + 1
    assert harness.counters.layout_passes == before.layout_passes
    assert not harness.frame_due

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
    harness.turn()
    assert ticks == []
    assert harness.nearest_deadline == 5.0

    harness.set_time(5.0)
    harness.turn()
    assert ticks == [(5.0, 0.0)]
    assert harness.nearest_deadline == 10.0
    assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)

    frames = harness.counters.frames
    harness.set_time(10.0)
    harness.turn()
    assert ticks == [(5.0, 0.0), (10.0, 5.0)]
    assert harness.nearest_deadline is None
    assert harness.counters.frames == frames + 1
    assert harness.last_display_list[0].color == Color(0.0, 0.0, 1.0, 1.0)


def test_shutdown_releases_app_backend_references():
    from quippy import App
    from quippy.testing import TestHarness

    harness = TestHarness(App(_color_root([])))
    app = harness.app
    platform = harness.platform
    renderer = harness.renderer
    harness.turn()
    harness.close()

    assert app.platform is None
    assert app.renderer is None
    assert app.text_measurer is None
    assert harness.platform is platform
    assert harness.renderer is renderer
