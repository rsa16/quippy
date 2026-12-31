"""Offscreen native renderer: clear, solid fills, readback, errors, and lifecycle."""

import gc
import sys
import threading

import pytest

from quippy.geometry import Offset, Rect
from quippy.rendering import (
    Fill,
    Fragment,
    PaintState,
    PresentOutcome,
    RendererClosedError,
    RendererInitError,
    RenderError,
    RenderOutcome,
    SceneEntry,
    SceneUpdate,
    UniformBorder,
)
from quippy.style import Color
from quippy.testing import OffscreenRenderer

pytestmark = [pytest.mark.harness, pytest.mark.gpu]

WHITE = Color(1.0, 1.0, 1.0, 1.0)
BLACK = Color(0.0, 0.0, 0.0, 1.0)
RED = Color(1.0, 0.0, 0.0, 1.0)


def _pixel(data: bytes, width: int, x: int, y: int) -> tuple[int, ...]:
    start = (y * width + x) * 4
    return tuple(data[start : start + 4])


def _drawn_box(data: bytes, width: int, color: tuple[int, ...]) -> set[tuple[int, int]]:
    return {
        (index % width, index // width)
        for index in range(len(data) // 4)
        if tuple(data[index * 4 : index * 4 + 4]) == color
    }


def _box(left: int, top: int, right: int, bottom: int) -> set[tuple[int, int]]:
    return {(x, y) for x in range(left, right) for y in range(top, bottom)}


def _forged(**changes: object) -> Fill:
    command = Fill(Rect(0, 0, 4, 4))
    for name, value in changes.items():
        object.__setattr__(command, name, value)
    return command


def test_empty_display_list_clears_to_background():
    background = Color.hex("#336699")

    with OffscreenRenderer(70, 3, background=background) as renderer:
        assert renderer.render(()) == RenderOutcome.DRAWN
        assert renderer.present() == PresentOutcome.PRESENTED
        data = renderer.readback_rgba()

        assert data == bytes((0x33, 0x66, 0x99, 0xFF)) * (70 * 3)
        assert renderer.readback_rgba() == data


def test_renderer_info_describes_the_vulkan_adapter():
    with OffscreenRenderer(1, 1) as renderer:
        info = renderer.renderer_info

        assert info.backend == "vulkan"
        assert info.adapter_name
        assert info.device_type in {
            "discrete_gpu",
            "integrated_gpu",
            "virtual_gpu",
            "software",
            "other",
        }
        assert info.surface_format == "Rgba8UnormSrgb"
        assert info.present_mode is None


@pytest.mark.parametrize(
    ("command", "scale", "expected"),
    [
        (Fill(Rect(2, 1, 4, 3), color=RED), 1.0, _box(2, 1, 6, 4)),
        (Fill(Rect(1, 1, 2, 2), color=RED), 2.0, _box(2, 2, 6, 6)),
        (Fill(Rect(0, 0, 2, 2), color=RED, transform=(2.0, 3.0, 1.0, 1.0)), 1.0, _box(1, 1, 5, 7)),
        (Fill(Rect(0, 0, 8, 8), color=RED, clip=Rect(1, 2, 3, 4)), 1.0, _box(1, 2, 4, 6)),
        (Fill(Rect(0, 0, 8, 8), color=RED, clip=Rect(9, 9, 1, 1)), 1.0, set()),
        (Fill(Rect(1, 1, 4, 4), radius=2.0, color=RED), 1.0, _box(1, 1, 5, 5)),
    ],
    ids=["rect", "scale", "transform", "clip", "clipped-away", "radius-is-square-for-now"],
)
def test_solid_fill_covers_exactly_its_device_rect(command, scale, expected):
    with OffscreenRenderer(8, 8, scale=scale, background=WHITE) as renderer:
        renderer.render((command,))

        assert _drawn_box(renderer.readback_rgba(), 8, (255, 0, 0, 255)) == expected


def test_opacity_and_alpha_blend_in_linear_light_in_paint_order():
    half_white = Color(1.0, 1.0, 1.0, 0.5)

    with OffscreenRenderer(2, 1, background=BLACK) as renderer:
        renderer.render(
            (
                Fill(Rect(0, 0, 1, 1), color=WHITE, opacity=0.5),
                Fill(Rect(1, 0, 1, 1), color=RED),
                Fill(Rect(1, 0, 1, 1), color=half_white),
            )
        )
        data = renderer.readback_rgba()

    assert _pixel(data, 2, 0, 0) == pytest.approx((188, 188, 188, 255), abs=1)
    assert _pixel(data, 2, 1, 0) == pytest.approx((255, 188, 188, 255), abs=1)


def test_retained_update_matches_direct_render_and_reuses_clean_fragments():
    child = (Fill(Rect(0, 0, 3, 3), color=RED),)
    state = PaintState(clip=Rect(0, 0, 6, 6), opacity=0.5, transform=(2.0, 2.0, 0.0, 0.0))
    entry = SceneEntry(2, state, Offset(1, 1))
    direct = (entry.state.flatten_command(child[0], delta=entry.offset),)

    with OffscreenRenderer(8, 8) as renderer:
        renderer.render(direct)
        expected = renderer.readback_rgba()

        outcome = renderer.update_scene(
            SceneUpdate(SceneEntry(1), upserts=(Fragment(1, (entry,)), Fragment(2, child)))
        )
        assert outcome == RenderOutcome.DRAWN
        assert renderer.readback_rgba() == expected

        renderer.update_scene(SceneUpdate(SceneEntry(1)))
        assert renderer.readback_rgba() == expected

        renderer.update_scene(SceneUpdate(None))
        assert renderer.readback_rgba() == bytes((255,)) * (8 * 8 * 4)


@pytest.mark.parametrize(
    "command",
    [
        _forged(opacity=2.0),
        _forged(radius=-1.0),
        _forged(radius=float("nan")),
        _forged(rect=Offset(0, 0)),
        _forged(clip=object()),
        _forged(transform=(0.0, 1.0, 0.0, 0.0)),
        _forged(transform=(1.0, 1.0, 1e39, 0.0)),
        _forged(color=object()),
        UniformBorder(Rect(0, 0, 4, 4)),
        object(),
    ],
    ids=[
        "opacity",
        "negative-radius",
        "nan",
        "rect-type",
        "clip-type",
        "zero-scale",
        "f32-overflow",
        "color-type",
        "unsupported-command",
        "not-a-command",
    ],
)
@pytest.mark.parametrize("retained", [False, True], ids=["direct", "retained"])
def test_invalid_command_raises_render_error_and_poisons(command, retained):
    renderer = OffscreenRenderer(4, 4)
    fragment = Fragment(1)
    object.__setattr__(fragment, "items", (Fill(Rect(0, 0, 4, 4)), command))

    with pytest.raises(RenderError):
        if retained:
            renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(fragment,)))
        else:
            renderer.render(fragment.items)

    with pytest.raises(RendererClosedError):
        renderer.render(())
    with pytest.raises(RendererClosedError):
        renderer.readback_rgba()
    renderer.close()
    renderer.close()


def test_invalid_scene_references_raise_render_error():
    with OffscreenRenderer(4, 4) as renderer, pytest.raises(RenderError):
        renderer.update_scene(SceneUpdate(SceneEntry(9)))


def test_fresh_renderer_starts_with_an_empty_cache():
    with OffscreenRenderer(4, 4) as first:
        fragment = Fragment(1, (Fill(Rect(0, 0, 4, 4)),))
        first.update_scene(SceneUpdate(SceneEntry(1), upserts=(fragment,)))

    with OffscreenRenderer(4, 4) as second, pytest.raises(RenderError):
        second.update_scene(SceneUpdate(SceneEntry(1)))


def test_wrong_top_level_types_raise_type_error_without_poisoning():
    with OffscreenRenderer(4, 4) as renderer:
        with pytest.raises(TypeError):
            renderer.render([Fill(Rect(0, 0, 4, 4))])
        with pytest.raises(TypeError):
            renderer.update_scene(())

        assert renderer.render(()) == RenderOutcome.DRAWN


def test_rust_retains_no_python_objects():
    command = Fill(Rect(0, 0, 4, 4))
    commands = (command,)
    fragment = Fragment(1, commands)
    update = SceneUpdate(SceneEntry(1), upserts=(fragment,))
    tracked = (command, commands, fragment, update)

    with OffscreenRenderer(4, 4) as renderer:
        before = [sys.getrefcount(value) for value in tracked]
        renderer.render(commands)
        renderer.update_scene(update)

        assert [sys.getrefcount(value) for value in tracked] == before


def test_readback_before_a_drawn_frame_raises_render_error():
    with OffscreenRenderer(4, 4) as renderer, pytest.raises(RenderError):
        renderer.readback_rgba()


def test_zero_size_renderer_skips_and_cannot_be_read_back():
    with OffscreenRenderer(0, 4) as renderer:
        assert renderer.render(()) == RenderOutcome.SKIPPED
        assert renderer.update_scene(SceneUpdate(None)) == RenderOutcome.SKIPPED
        with pytest.raises(RenderError):
            renderer.readback_rgba()


def test_closed_renderer_rejects_every_operation_but_close():
    renderer = OffscreenRenderer(4, 4)
    renderer.close()
    renderer.close()

    for operation in (
        lambda: renderer.render(()),
        lambda: renderer.render((object(),)),
        lambda: renderer.update_scene(SceneUpdate(None)),
        renderer.present,
        renderer.readback_rgba,
    ):
        with pytest.raises(RendererClosedError):
            operation()


def test_unclosed_renderer_and_cross_thread_use_are_safe():
    renderer = OffscreenRenderer(4, 4)
    outcomes: list[RenderOutcome] = []
    worker = threading.Thread(
        target=lambda target: outcomes.append(target.render(())), args=(renderer,)
    )
    worker.start()
    worker.join()

    assert outcomes == [RenderOutcome.DRAWN]
    del renderer
    gc.collect()


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({"width": -1}, ValueError),
        ({"height": True}, TypeError),
        ({"width": 1.5}, TypeError),
        ({"scale": 0.0}, ValueError),
        ({"scale": float("inf")}, ValueError),
        ({"scale": "1"}, TypeError),
        ({"background": "white"}, TypeError),
    ],
)
def test_constructor_argument_validation(arguments, error):
    values: dict[str, object] = {"width": 4, "height": 4}
    values.update(arguments)

    with pytest.raises(error):
        OffscreenRenderer(**values)


def test_wgpu_validation_panic_becomes_a_typed_error():
    with pytest.raises(RendererInitError):
        OffscreenRenderer(1 << 20, 1)


@pytest.mark.parametrize("retained", [False, True], ids=["direct", "retained"])
def test_values_that_overflow_the_wire_raise_render_error(overflowing_update, retained):
    with OffscreenRenderer(8, 8) as renderer, pytest.raises(RenderError):
        if retained:
            renderer.update_scene(overflowing_update)
        else:
            root = overflowing_update.root
            (command,) = overflowing_update.upserts[0].items
            renderer.render((root.state.flatten_command(command, delta=root.offset),))


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit, MemoryError])
@pytest.mark.parametrize("retained", [False, True], ids=["direct", "retained"])
def test_interrupts_raised_by_a_command_pass_through_without_poisoning(error, retained):
    class Hostile:
        kind = "fill"

        @property
        def rect(self) -> Rect:
            raise error

    fragment = Fragment(1)
    object.__setattr__(fragment, "items", (Hostile(),))

    with OffscreenRenderer(4, 4) as renderer:
        with pytest.raises(error):
            if retained:
                renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(fragment,)))
            else:
                renderer.render(fragment.items)

        assert renderer.render(()) == RenderOutcome.DRAWN
