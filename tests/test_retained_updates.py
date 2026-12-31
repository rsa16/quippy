"""Retained scene updates: composer reconstruction and the recording renderer."""

import pytest

from quippy.geometry import Offset, Rect, Size
from quippy.rendering import (
    DropShadow,
    Fill,
    Fragment,
    GlyphRun,
    PaintState,
    ReferenceComposer,
    RendererClosedError,
    RenderError,
    RenderOutcome,
    SceneEntry,
    SceneUpdate,
    UniformBorder,
)
from quippy.style import Color
from quippy.testing import FixedShapedParagraph, RecordingRendererBackend

pytestmark = pytest.mark.harness

RED = Color(1.0, 0.0, 0.0, 1.0)
BLUE = Color(0.0, 0.0, 1.0, 1.0)


def _fill(x: float, color: Color = RED) -> Fill:
    return Fill(Rect(x, 0, 10, 10), color=color)


def test_composer_preserves_interleaved_order_and_composes_entry_state():
    composer = ReferenceComposer()
    child = Fragment(2, (_fill(1, BLUE),))
    root = Fragment(
        1,
        (
            _fill(0),
            SceneEntry(2, PaintState(opacity=0.5), Offset(100, 20)),
            _fill(2),
        ),
    )

    commands = composer.apply(SceneUpdate(SceneEntry(1), upserts=(root, child)))

    assert commands == (
        _fill(0),
        Fill(Rect(101, 20, 10, 10), color=BLUE, opacity=0.5),
        _fill(2),
    )


def test_composer_keeps_shape_kinds_in_tree_order_with_local_effect_values():
    box = Rect(0, 0, 10, 10)
    shadow = DropShadow(box, 2.0, Offset(1, 2), 3.0, BLUE)
    border = UniformBorder(box, 2.0, 1.5, RED)
    update = SceneUpdate(
        SceneEntry(1),
        upserts=(
            Fragment(1, (shadow, SceneEntry(2, PaintState(opacity=0.5), Offset(4, 0)), _fill(2))),
            Fragment(2, (border, shadow)),
        ),
    )

    commands = ReferenceComposer().apply(update)

    assert commands == (
        shadow,
        UniformBorder(Rect(4, 0, 10, 10), 2.0, 1.5, RED, opacity=0.5),
        DropShadow(Rect(4, 0, 10, 10), 2.0, Offset(1, 2), 3.0, BLUE, opacity=0.5),
        _fill(2),
    )


def test_composer_keeps_glyph_runs_in_order_and_composes_their_origin():
    paragraph = FixedShapedParagraph("x", Size(8, 16), (), "left")
    run = GlyphRun(paragraph, Offset(1, 2), BLUE)
    update = SceneUpdate(
        SceneEntry(1),
        upserts=(
            Fragment(1, (_fill(0), SceneEntry(2, PaintState(opacity=0.5), Offset(10, 20)), run)),
            Fragment(2, (run, _fill(1))),
        ),
    )

    commands = ReferenceComposer().apply(update)

    assert commands == (
        _fill(0),
        GlyphRun(paragraph, Offset(11, 22), BLUE, opacity=0.5),
        Fill(Rect(11, 20, 10, 10), color=RED, opacity=0.5),
        run,
    )
    assert commands[1].paragraph is paragraph


def test_composer_rejects_a_glyph_origin_that_maps_out_of_range():
    run = GlyphRun(object(), Offset(3e38, 0), transform=(10.0, 1.0, 0.0, 0.0))

    with pytest.raises(RenderError):
        ReferenceComposer().apply(SceneUpdate(SceneEntry(1), upserts=(Fragment(1, (run,)),)))


def test_composer_composes_nested_entries_innermost_first():
    composer = ReferenceComposer()
    update = SceneUpdate(
        SceneEntry(1, PaintState(transform=(2.0, 2.0, 0.0, 0.0))),
        upserts=(
            Fragment(1, (SceneEntry(2, offset=Offset(10, 0)),)),
            Fragment(2, (SceneEntry(3, PaintState(opacity=0.5), Offset(5, 0)),)),
            Fragment(3, (_fill(1),)),
        ),
    )

    (command,) = composer.apply(update)

    assert command.rect == Rect(16, 0, 10, 10)
    assert command.opacity == 0.5
    assert command.transform == (2.0, 2.0, 0.0, 0.0)


def test_composer_reuses_clean_fragments_and_applies_drops():
    composer = ReferenceComposer()
    composer.apply(
        SceneUpdate(
            SceneEntry(1),
            upserts=(Fragment(1, (SceneEntry(2),)), Fragment(2, (_fill(0),))),
        )
    )

    moved = composer.apply(
        SceneUpdate(SceneEntry(1), upserts=(Fragment(1, (SceneEntry(2, offset=Offset(7, 0)),)),))
    )
    dropped = composer.apply(SceneUpdate(SceneEntry(1), upserts=(Fragment(1),), drops=(2,)))

    assert moved == (Fill(Rect(7, 0, 10, 10), color=RED),)
    assert dropped == ()


@pytest.mark.parametrize(
    "update",
    [
        SceneUpdate(SceneEntry(9)),
        SceneUpdate(SceneEntry(1), drops=(9,)),
        SceneUpdate(SceneEntry(1), drops=(2,)),
        SceneUpdate(SceneEntry(1), upserts=(Fragment(3), Fragment(3))),
        SceneUpdate(SceneEntry(1), upserts=(Fragment(2),), drops=(2,)),
        SceneUpdate(SceneEntry(1), upserts=(Fragment(2, (SceneEntry(1),)),)),
        SceneUpdate(SceneEntry(1), upserts=(Fragment(1, (SceneEntry(2), SceneEntry(2))),)),
    ],
    ids=[
        "unknown-root",
        "unknown-drop",
        "drop-still-referenced",
        "duplicate-upsert",
        "upsert-and-drop",
        "cycle",
        "shared-child",
    ],
)
def test_composer_rejects_invalid_updates_without_touching_the_cache(update):
    composer = ReferenceComposer()
    base = SceneUpdate(
        SceneEntry(1),
        upserts=(Fragment(1, (SceneEntry(2),)), Fragment(2, (_fill(0),))),
    )
    before = composer.apply(base)

    with pytest.raises(RenderError):
        composer.apply(update)

    assert composer.apply(SceneUpdate(SceneEntry(1))) == before


def test_scene_types_validate_their_arguments():
    with pytest.raises(TypeError):
        SceneEntry(True)
    with pytest.raises(ValueError):
        SceneEntry(-1)
    with pytest.raises(ValueError):
        Fragment(2**64)
    with pytest.raises(TypeError):
        Fragment(1, [_fill(0)])
    with pytest.raises(TypeError):
        Fragment(1, (object(),))
    with pytest.raises(TypeError):
        SceneUpdate(1)
    with pytest.raises(TypeError):
        ReferenceComposer().apply(())


def test_recording_backend_reconstructs_frames_from_retained_updates():
    renderer = RecordingRendererBackend()
    update = SceneUpdate(SceneEntry(1), upserts=(Fragment(1, (_fill(0),)),))

    assert renderer.update_scene(update) == RenderOutcome.DRAWN
    assert renderer.update_scene(SceneUpdate(SceneEntry(1))) == RenderOutcome.DRAWN

    assert renderer.display_lists == ((_fill(0),), (_fill(0),))
    assert renderer.frame_count == 2
    assert renderer.lifecycle == ["update_scene", "update_scene"]

    renderer.close()
    with pytest.raises(RendererClosedError):
        renderer.update_scene(SceneUpdate(SceneEntry(1)))


def test_composer_rejects_values_the_native_wire_cannot_hold(overflowing_update):
    with pytest.raises(RenderError):
        ReferenceComposer().apply(overflowing_update)


def test_recording_backend_is_poisoned_by_a_render_error():
    renderer = RecordingRendererBackend()

    with pytest.raises(RenderError):
        renderer.update_scene(SceneUpdate(SceneEntry(9)))

    for operation in (
        lambda: renderer.render(()),
        lambda: renderer.update_scene(SceneUpdate(None)),
        renderer.present,
    ):
        with pytest.raises(RendererClosedError):
            operation()

    renderer.close()
    assert renderer.lifecycle == ["close"]


def test_closed_recording_backend_rejects_frames():
    renderer = RecordingRendererBackend()
    renderer.close()

    with pytest.raises(RendererClosedError):
        renderer.render(())
    with pytest.raises(RendererClosedError):
        renderer.present()
