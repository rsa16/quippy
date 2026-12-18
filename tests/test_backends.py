"""Behavior checks for the headless testing backends."""

import pytest

pytestmark = pytest.mark.harness


def test_fake_platform_backend_records_clock_events_deadlines_and_lifecycle():
    from quippy.testing import FakePlatformBackend

    platform = FakePlatformBackend()
    assert platform.monotonic() == 0.0
    platform.set(1.25)
    platform.advance(0.5)
    assert platform.monotonic() == pytest.approx(1.75)
    with pytest.raises(ValueError):
        platform.advance(-1.0)

    first = object()
    second = object()
    platform.queue_event(first)
    platform.queue_event(second)
    assert platform.has_queued_events()
    assert platform.poll_events() == (first, second)
    assert platform.poll_events() == ()
    assert not platform.has_queued_events()

    assert platform.nearest_deadline is None
    platform.schedule_deadline(4.0)
    assert platform.nearest_deadline == 4.0
    assert platform.deadline_requests[-1] == 4.0
    platform.schedule_deadline(None)
    assert platform.nearest_deadline is None

    platform.create_window(
        title="Quippy",
        width=800,
        height=600,
        resizable=True,
        min_size=None,
    )
    platform.show_window()
    platform.destroy_window()
    assert platform.lifecycle == ["create", "show", "destroy"]
    platform.wake()
    assert platform.wake_count == 1
    assert platform.lifecycle == ["create", "show", "destroy"]

    assert platform.wait_for_event(None) is False
    assert platform.would_block_count == 1
    assert len(platform.would_block_records) == 1
    assert platform.monotonic() == pytest.approx(1.75)


def test_recording_renderer_backend_records_ordered_commands_and_counters():
    from quippy import Color, Fill
    from quippy.geometry import Rect
    from quippy.runtime import PresentOutcome, RenderOutcome
    from quippy.testing import RecordingRendererBackend

    renderer = RecordingRendererBackend()
    renderer.create(
        "fake-surface",
        width_px=800,
        height_px=600,
        scale=1.0,
        vsync=True,
        background=Color(1, 1, 1, 1),
    )
    command_a = Fill(Rect(0, 0, 10, 10), 0.0, Color(1, 0, 0, 1))
    command_b = Fill(Rect(1, 2, 3, 4), 0.0, Color(0, 0, 1, 1))
    display_list = (command_a, command_b)

    assert renderer.render(display_list) == RenderOutcome.DRAWN
    assert renderer.present() == PresentOutcome.PRESENTED
    assert renderer.render(()) == RenderOutcome.DRAWN
    assert renderer.present() == PresentOutcome.PRESENTED

    assert renderer.frame_count == 2
    assert renderer.present_count == 2
    assert renderer.display_lists == (display_list, ())
    assert renderer.display_lists[0] == (command_a, command_b)
    assert renderer.last_display_list == ()
    assert renderer.lifecycle == ["create", "render", "present", "render", "present"]
    assert renderer.renderer_calls == 5

    renderer.resize(width_px=1024, height_px=768, scale=2.0)
    renderer.close()
    assert renderer.close_count == 1
    assert renderer.lifecycle[-2:] == ["resize", "close"]
