"""Image commands drawn by the native renderer: ownership, sampling, order and retention."""

import gc
import struct
import zlib
from pathlib import Path

import pytest

from quippy.geometry import Offset, Rect
from quippy.rendering import (
    Fill,
    Fragment,
    Image,
    PaintState,
    RendererClosedError,
    RenderError,
    SceneEntry,
    SceneUpdate,
)
from quippy.runtime import Runtime
from quippy.style import Color
from quippy.testing import OffscreenRenderer
from quippy.widgets import Image as ImageWidget

pytestmark = [pytest.mark.harness, pytest.mark.gpu]

IMAGES = Path(__file__).parent / "images"
PNG = IMAGES / "quadrants.png"
FULL = Rect(0, 0, 24, 16)

# The color inside each quadrant of the fixtures, and where to sample it.
RED, GREEN, BLUE, YELLOW = (211, 47, 47), (56, 142, 60), (25, 118, 210), (251, 192, 45)
CORNERS = ((5, 3), (17, 3), (5, 11), (17, 11))
WHITE = (255, 255, 255)


def _draw(renderer, *commands):
    renderer.render(commands)
    return renderer.readback_rgba()


def _at(data, x, y, width=24):
    return tuple(data[(y * width + x) * 4 : (y * width + x) * 4 + 3])


def _corners(data):
    return tuple(_at(data, *corner) for corner in CORNERS)


def _near(actual, expected, by=2):
    return all(abs(a - b) <= by for a, b in zip(actual, expected, strict=True))


@pytest.mark.parametrize("name", ["quadrants.png", "quadrants.jpg", "progressive.jpg"])
def test_image_draws_its_pixels(name):
    with OffscreenRenderer(24, 16) as renderer:
        handle = renderer.image_store.decode(IMAGES / name)
        data = _draw(renderer, Image(handle, FULL, FULL))

    for actual, expected in zip(_corners(data), (RED, GREEN, BLUE, YELLOW), strict=True):
        assert _near(actual, expected, by=3)


def test_source_rect_selects_the_drawn_pixels():
    with OffscreenRenderer(24, 16) as renderer:
        handle = renderer.image_store.decode(PNG)
        data = _draw(renderer, Image(handle, Rect(12, 8, 12, 8), FULL))

    assert set(_corners(data)) == {YELLOW}


def test_transform_clip_and_opacity_apply_to_images():
    with OffscreenRenderer(24, 16) as renderer:
        handle = renderer.image_store.decode(PNG)
        image = Image(
            handle,
            FULL,
            Rect(0, 0, 12, 8),
            clip=Rect(0, 0, 12, 16),
            transform=(2.0, 2.0, 0.0, 0.0),
        )
        clipped = _draw(renderer, image)
        hidden = _draw(renderer, Image(handle, FULL, FULL, opacity=0.0))

    assert _corners(clipped) == (RED, WHITE, BLUE, WHITE)
    assert set(_corners(hidden)) == {WHITE}


def test_images_shapes_and_images_paint_in_display_list_order():
    cover = Fill(Rect(0, 0, 24, 8), color=Color(0.0, 0.0, 0.0, 1.0))

    with OffscreenRenderer(24, 16) as renderer:
        handle = renderer.image_store.decode(PNG)
        image = Image(handle, FULL, FULL)
        top = Image(handle, Rect(12, 8, 12, 8), Rect(0, 0, 12, 8))
        data = _draw(renderer, image, cover, top)

    assert _corners(data) == (YELLOW, (0, 0, 0), BLUE, YELLOW)


def test_alpha_blends_in_linear_light_without_dark_fringes():
    with OffscreenRenderer(96, 64) as renderer:
        handle = renderer.image_store.decode(IMAGES / "translucent.png")
        data = _draw(renderer, Image(handle, FULL, Rect(0, 0, 96, 64)))

    assert _near(_at(data, 72, 16, 96), WHITE, by=0)
    # Half-alpha yellow over white, composed in linear light.
    assert _near(_at(data, 72, 48, 96), (253, 226, 189))
    # Filtering from opaque red into transparency never darkens toward black.
    edge = [_at(data, x, 16, 96) for x in range(40, 56)]
    assert all(r >= RED[0] - 2 and g >= RED[1] - 2 for r, g, _ in edge), edge


def test_handles_outlive_the_renderer_and_the_store_that_made_them():
    with OffscreenRenderer(24, 16) as first:
        store = first.image_store
        handle = store.decode(PNG)
        expected = _draw(first, Image(handle, FULL, FULL))

    with OffscreenRenderer(24, 16, image_store=store) as second:
        del store
        gc.collect()

        assert _draw(second, Image(handle, FULL, FULL)) == expected


def _foreign_handle():
    with OffscreenRenderer(1, 1) as other:
        return other.image_store.decode(PNG)


def _paragraph():
    with OffscreenRenderer(1, 1) as other:
        return other.text_engine.layout("x").paragraph


@pytest.mark.parametrize(
    "handle", [_foreign_handle, object, _paragraph], ids=["other-store", "object", "paragraph"]
)
@pytest.mark.parametrize("retained", [False, True], ids=["direct", "retained"])
def test_foreign_handles_are_rejected_before_drawing(handle, retained):
    commands = (Fill(Rect(0, 0, 4, 4)), Image(handle(), FULL, Rect(0, 0, 4, 4)))

    with OffscreenRenderer(4, 4) as renderer:
        with pytest.raises(RenderError, match="image handle"):
            if retained:
                renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(Fragment(1, commands),)))
            else:
                renderer.render(commands)

        with pytest.raises(RendererClosedError):
            renderer.readback_rgba()


@pytest.mark.parametrize(
    "source", [Rect(1e39, 0, 1, 1), Rect(0, 0, 1e39, 1)], ids=["origin", "extent"]
)
def test_unrepresentable_source_rects_are_rejected(source):
    with OffscreenRenderer(4, 4) as renderer:
        handle = renderer.image_store.decode(PNG)

        with pytest.raises(RenderError, match="source"):
            renderer.render((Image(handle, source, Rect(0, 0, 4, 4)),))


def _wide_png(width):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(width + 1)))
        + chunk(b"IEND", b"")
    )


def test_an_image_too_large_for_a_texture_is_a_render_error():
    with OffscreenRenderer(4, 4) as renderer:
        handle = renderer.image_store.decode(_wide_png(40_000))

        with pytest.raises(RenderError, match="40000x1"):
            renderer.render((Image(handle, Rect(0, 0, 40_000, 1), Rect(0, 0, 4, 4)),))


def test_retained_image_fragments_match_direct_drawing_across_rebuilds():
    state = PaintState(clip=Rect(0, 0, 40, 30), opacity=0.75, transform=(1.5, 1.5, 2.0, 1.0))
    offset = Offset(4, 3)

    with OffscreenRenderer(64, 48) as renderer:
        handle = renderer.image_store.decode(PNG)
        image = Image(handle, FULL, FULL)
        items = (Fill(Rect(2, 2, 10, 10)), image, Fill(Rect(8, 8, 6, 6), radius=3))
        root = Fragment(1, (SceneEntry(2, state, offset),))

        renderer.update_scene(SceneUpdate(SceneEntry(1), upserts=(root, Fragment(2, items))))
        retained = renderer.readback_rgba()
        direct = _draw(
            renderer, *(state.flatten_command(command, delta=offset) for command in items)
        )
        # The cached fragment still holds the handle once every other reference is gone.
        del handle, image, items
        gc.collect()
        renderer.update_scene(SceneUpdate(SceneEntry(1)))

        assert retained == direct
        assert renderer.readback_rgba() == retained


def test_a_runtime_given_the_renderers_store_paints_handles_it_can_draw():
    with OffscreenRenderer(24, 16) as renderer:
        runtime = Runtime(
            platform=None,
            renderer=None,
            text_measurer=None,
            viewport_width=24,
            viewport_height=16,
            image_store=renderer.image_store,
        )
        runtime.mount(ImageWidget(PNG))
        runtime.layout()
        data = _draw(renderer, *runtime.paint())
        runtime.unmount()

    assert _corners(data) == (RED, GREEN, BLUE, YELLOW)
