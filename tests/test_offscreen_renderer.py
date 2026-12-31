"""Offscreen native renderer: clear, solid fills, readback, errors, and lifecycle."""

import gc
import sys
import threading

import pytest

from quippy.geometry import Offset, Rect
from quippy.rendering import (
    DropShadow,
    Fill,
    Fragment,
    GlyphRun,
    PaintState,
    PresentOutcome,
    ReferenceComposer,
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


def _forged(kind: type = Fill, **changes: object) -> object:
    command = kind(Rect(0, 0, 4, 4))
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
        (Fill(Rect(1, 1, 0, 4), color=RED), 1.0, set()),
    ],
    ids=["rect", "scale", "transform", "clip", "clipped-away", "empty"],
)
def test_solid_fill_covers_exactly_its_device_rect(command, scale, expected):
    with OffscreenRenderer(8, 8, scale=scale, background=WHITE) as renderer:
        renderer.render((command,))

        assert _drawn_box(renderer.readback_rgba(), 8, (255, 0, 0, 255)) == expected


def _render(*commands, size: int = 8, scale: float = 1.0) -> bytes:
    with OffscreenRenderer(size, size, scale=scale, background=WHITE) as renderer:
        renderer.render(commands)
        return renderer.readback_rgba()


def _gray(data: bytes, x: int, y: int, width: int = 8) -> int:
    return _pixel(data, width, x, y)[0]


def test_rounded_fill_leaves_corners_open_and_antialiases_the_arc():
    data = _render(Fill(Rect(0, 0, 8, 8), radius=4.0, color=BLACK))

    for x, y in ((0, 0), (7, 0), (0, 7), (7, 7)):
        assert _gray(data, x, y) == 255
    assert _gray(data, 4, 4) == 0
    # Edge midpoints sit 0.46 px inside the circle: nearly, not fully, covered.
    for x, y in ((3, 0), (0, 3), (7, 4), (4, 7)):
        assert _gray(data, x, y) == pytest.approx(53, abs=8)
    # The arc leaves this pixel about one fifth covered.
    assert _gray(data, 1, 0) == pytest.approx(231, abs=4)


def test_radius_is_clamped_to_half_the_smaller_side():
    clamped = _render(Fill(Rect(0, 1, 8, 4), radius=2.0, color=BLACK))

    assert _render(Fill(Rect(0, 1, 8, 4), radius=100.0, color=BLACK)) == clamped


def test_edge_through_a_pixel_center_covers_half_of_it_in_linear_light():
    data = _render(Fill(Rect(1.5, 0, 4, 8), color=BLACK))

    assert _gray(data, 0, 4) == 255
    assert _gray(data, 1, 4) == pytest.approx(188, abs=1)
    assert _gray(data, 2, 4) == 0


def test_non_uniform_scale_stretches_corners_with_the_box():
    data = _render(
        Fill(Rect(0, 0, 8, 8), radius=4.0, color=BLACK, transform=(2.0, 1.0, 0.0, 0.0)),
        size=16,
    )

    # An ellipse: wide flat span at the top center, open corners, full middle row.
    assert _gray(data, 0, 0, 16) == 255
    assert _gray(data, 15, 0, 16) == 255
    assert _gray(data, 8, 0, 16) < 40
    assert _gray(data, 1, 4, 16) == 0


def test_border_paints_a_ring_inside_the_box():
    data = _render(UniformBorder(Rect(1, 1, 6, 6), width=2.0, color=RED))

    assert _drawn_box(data, 8, (255, 0, 0, 255)) == _box(1, 1, 7, 7) - _box(3, 3, 5, 5)


def test_rounded_border_follows_the_fill_outline_and_stays_hollow():
    data = _render(UniformBorder(Rect(0, 0, 16, 16), radius=8.0, width=3.0, color=BLACK), size=16)
    fill = _render(Fill(Rect(0, 0, 16, 16), radius=8.0, color=BLACK), size=16)

    assert _gray(data, 1, 1, 16) == _gray(fill, 1, 1, 16) == 255
    assert _gray(data, 4, 1, 16) == _gray(fill, 4, 1, 16)
    assert _gray(data, 8, 1, 16) == 0
    assert _gray(data, 8, 8, 16) == 255


@pytest.mark.parametrize("width", [2.5, 2.6])
def test_border_of_half_the_box_leaves_no_seam(width):
    box = Rect(1, 1, 6, 5)

    assert _render(UniformBorder(box, width=width, color=BLACK)) == _render(Fill(box, color=BLACK))


def test_border_wider_than_the_box_fills_it():
    data = _render(UniformBorder(Rect(1, 1, 4, 4), width=10.0, color=RED))

    assert _drawn_box(data, 8, (255, 0, 0, 255)) == _box(1, 1, 5, 5)


def _shadow(**changes: object) -> DropShadow:
    values: dict[str, object] = {"rect": Rect(4, 4, 8, 8), "color": BLACK}
    values.update(changes)
    return DropShadow(**values)  # type: ignore[arg-type]  # overrides are untyped


def test_hard_shadow_is_the_box_moved_by_its_offset():
    data = _render(_shadow(rect=Rect(1, 1, 3, 3), color=RED, offset=Offset(2, 3)))

    assert _drawn_box(data, 8, (255, 0, 0, 255)) == _box(3, 4, 6, 7)


def test_blurred_shadow_fades_outwards_past_the_box():
    data = _render(_shadow(blur=3.0), size=16)
    ramp = [_gray(data, x, 8, 16) for x in range(16)]

    assert ramp[0] == ramp[15] == 255
    assert ramp[1] < 255 and ramp[14] < 255
    assert ramp[1:9] == sorted(ramp[1:9], reverse=True)
    assert ramp[8] == 0
    # Either side of the outline is about half covered.
    assert ramp[3] > 188 > ramp[4]


def test_shadow_is_tightened_only_by_the_clip():
    data = _render(
        _shadow(blur=3.0, offset=Offset(3, 0), clip=Rect(0, 0, 14, 8)),
        size=16,
    )

    assert _gray(data, 13, 7, 16) < 255
    assert _gray(data, 14, 7, 16) == 255
    assert _gray(data, 13, 8, 16) == 255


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
        _forged(UniformBorder, width=0.0),
        _forged(UniformBorder, width=float("inf")),
        _forged(DropShadow, blur=-1.0),
        _forged(DropShadow, offset=object()),
        _forged(DropShadow, offset=Offset(1e39, 0)),
        GlyphRun(paragraph=object()),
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
        "zero-border",
        "infinite-border",
        "negative-blur",
        "offset-type",
        "offset-overflow",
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


def test_retained_shapes_compose_like_the_reference_composer():
    box = Rect(1, 1, 8, 6)
    own = (
        DropShadow(box, 2.0, Offset(2, 1), 2.0, BLACK),
        Fill(box, 2.0, RED),
    )
    child = (
        DropShadow(box, 1.0, Offset(1, 2), 1.0, BLACK, clip=Rect(0, 0, 9, 9)),
        UniformBorder(box, 2.0, 1.0, BLACK, opacity=0.5, transform=(2.0, 1.0, 1.0, 0.0)),
    )
    state = PaintState(clip=Rect(2, 2, 20, 18), opacity=0.5, transform=(2.0, 2.0, 1.0, 0.0))
    update = SceneUpdate(
        SceneEntry(1),
        upserts=(
            Fragment(1, (own[0], SceneEntry(2, state, Offset(3, 1)), own[1])),
            Fragment(2, child),
        ),
    )
    moved = SceneUpdate(
        SceneEntry(1),
        upserts=(Fragment(1, (own[0], SceneEntry(2, offset=Offset(5, 5)), own[1])),),
    )
    composer = ReferenceComposer()

    with (
        OffscreenRenderer(24, 24) as retained,
        OffscreenRenderer(24, 24) as direct,
    ):
        for step in (update, moved, SceneUpdate(SceneEntry(1), upserts=(Fragment(1),), drops=(2,))):
            retained.update_scene(step)
            direct.render(composer.apply(step))

            assert retained.readback_rgba() == direct.readback_rgba()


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
