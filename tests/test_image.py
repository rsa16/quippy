"""The Image primitive without a GPU: decoding, layout, paint commands and retained updates."""

import os
import struct
import zlib
from pathlib import Path

import pytest

from quippy.geometry import Alignment, BoxConstraints, Offset, Rect, Size
from quippy.reactive import Signal
from quippy.rendering import (
    Fill,
    Fragment,
    PaintState,
    ReferenceComposer,
    RenderError,
    SceneEntry,
    SceneUpdate,
)
from quippy.rendering import (
    Image as ImageCommand,
)
from quippy.runtime import Runtime
from quippy.style import SurfaceStyle
from quippy.testing import TestHarness
from quippy.widgets import Box, Composite, CustomLayout, Image, ImageFit, RepaintBoundary
from quippy.widgets import Size as Sized

pytestmark = pytest.mark.harness

IMAGES = Path(__file__).parent / "images"
PNG = IMAGES / "quadrants.png"
JPEG = IMAGES / "quadrants.jpg"
PROGRESSIVE = IMAGES / "progressive.jpg"


def _store():
    """A fresh app image store."""
    return Runtime(platform=None, renderer=None, text_measurer=None).image_store


@pytest.mark.parametrize("path", [PNG, JPEG, PROGRESSIVE], ids=lambda path: path.name)
def test_store_decodes_png_and_jpeg(path):
    store = _store()

    assert store.decode(path).natural_size == (24, 16)
    assert store.decode(path.read_bytes()).natural_size == (24, 16)


def test_store_deduplicates_by_normalized_path_and_by_exact_bytes(tmp_path):
    store = _store()
    copy = tmp_path / "copy.png"
    copy.write_bytes(PNG.read_bytes())
    by_path = store.decode(copy)
    by_bytes = store.decode(PNG.read_bytes())

    assert store.decode(str(tmp_path / "missing" / ".." / "copy.png")) == by_path
    assert store.decode(os.path.relpath(copy)) == by_path
    assert store.decode(PNG.read_bytes()) == by_bytes
    assert by_bytes != by_path
    assert hash(store.decode(copy)) == hash(by_path)

    # No reload and no eviction: the file may change or vanish.
    copy.unlink()
    assert store.decode(copy) == by_path


@pytest.mark.parametrize("name", ["quadrants.jpg", "progressive.jpg"])
def test_truncated_jpegs_are_rejected_wherever_they_are_cut(name):
    data = (IMAGES / name).read_bytes()
    store = _store()
    accepted = []

    # Everything short of the two-byte end marker is incomplete.
    for length in range(len(data) - 2):
        try:
            store.decode(data[:length])
        except ValueError:
            continue
        accepted.append(length)

    assert accepted == []


def test_data_after_the_end_of_a_jpeg_is_ignored():
    trailer = b"\xff\xda appended by a camera"

    assert _store().decode(JPEG.read_bytes() + trailer).natural_size == (24, 16)


def test_an_image_needing_more_than_the_decode_budget_is_rejected():
    def chunk(kind, data):
        checksum = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + checksum

    # 144 million gray pixels fit the budget as decoded, but not as RGBA8.
    header = struct.pack(">IIBBBBB", 12_000, 12_000, 8, 0, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\0"))

    with pytest.raises(ValueError, match="too large"):
        _store().decode(png + chunk(b"IEND", b""))


def test_a_path_through_a_symlink_reads_the_file_the_system_would(tmp_path):
    (tmp_path / "real" / "sub").mkdir(parents=True)
    (tmp_path / "real" / "image.png").write_bytes(PNG.read_bytes())
    (tmp_path / "link").symlink_to(tmp_path / "real" / "sub")
    store = _store()

    handle = store.decode(f"{tmp_path}/link/../image.png")

    assert handle == store.decode(tmp_path / "real" / "image.png")


def test_store_handles_are_opaque():
    handle = _store().decode(PNG)

    assert [name for name in dir(handle) if not name.startswith("__")] == ["natural_size"]
    with pytest.raises(AttributeError):
        handle.natural_size = (1, 1)


def test_store_errors(tmp_path):
    store = _store()

    with pytest.raises(FileNotFoundError):
        store.decode(tmp_path / "absent.png")
    with pytest.raises(OSError):
        store.decode(tmp_path)

    gif = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
    for invalid in (b"", b"not an image", gif, PNG.read_bytes()[:40]):
        with pytest.raises(ValueError):
            store.decode(invalid)

    with pytest.raises(TypeError):
        store.decode(3)


def _shown(widget):
    """The harness after one frame of ``widget`` placed loosely in the viewport."""
    harness = TestHarness(Box(widget))
    harness.turn()
    return harness


def _image_node(harness):
    node = harness.node_tree
    while not isinstance(node.widget, Image):
        node = node.children[0]
    return node


def _command(harness):
    (command,) = harness.renderer.last_display_list
    return command


def test_image_defaults_and_wrong_types():
    image = Image(PNG)

    assert (image.fit, image.alignment, image.style) == (ImageFit.CONTAIN, Alignment.center, None)
    for source in (3, None, bytearray(b"x")):
        with pytest.raises(TypeError):
            Image(source)
    with pytest.raises(TypeError):
        Image(PNG, fit="contain")
    with pytest.raises(TypeError):
        Image(PNG, alignment=(0, 0))
    with pytest.raises(TypeError):
        Image(PNG, style=SurfaceStyle())


@pytest.mark.parametrize("source", [PNG, str(JPEG), PNG.read_bytes()], ids=["path", "str", "bytes"])
def test_image_measures_its_natural_size(source):
    assert _image_node(_shown(Image(source))).size == Size(24, 16)


def test_image_size_is_constrained():
    node = _image_node(_shown(Image(PNG, modifiers=(Sized(10, 40),))))

    assert node.size == Size(10, 40)


def test_missing_and_invalid_sources_fail_on_first_layout(tmp_path):
    with pytest.raises(FileNotFoundError):
        _shown(Image(tmp_path / "absent.png"))
    with pytest.raises(ValueError):
        _shown(Image(b"not an image"))


FULL = Rect(0, 0, 24, 16)


@pytest.mark.parametrize(
    ("fit", "alignment", "box", "source", "rect"),
    [
        (ImageFit.CONTAIN, Alignment.center, (48, 48), FULL, Rect(0, 8, 48, 32)),
        (ImageFit.CONTAIN, Alignment.top_left, (48, 48), FULL, Rect(0, 0, 48, 32)),
        (ImageFit.CONTAIN, Alignment.bottom_right, (48, 48), FULL, Rect(0, 16, 48, 32)),
        (ImageFit.COVER, Alignment.center, (48, 48), Rect(4, 0, 16, 16), Rect(0, 0, 48, 48)),
        (ImageFit.COVER, Alignment.center_left, (48, 48), Rect(0, 0, 16, 16), Rect(0, 0, 48, 48)),
        (ImageFit.COVER, Alignment.center_right, (48, 48), Rect(8, 0, 16, 16), Rect(0, 0, 48, 48)),
        (ImageFit.FILL, Alignment.top_left, (48, 48), FULL, Rect(0, 0, 48, 48)),
        (ImageFit.NONE, Alignment.center, (48, 48), FULL, Rect(12, 16, 24, 16)),
        (ImageFit.NONE, Alignment.center, (16, 12), Rect(4, 2, 16, 12), Rect(0, 0, 16, 12)),
        (ImageFit.NONE, Alignment.bottom_right, (16, 12), Rect(8, 4, 16, 12), Rect(0, 0, 16, 12)),
    ],
)
def test_fit_and_alignment_map_to_source_and_destination(fit, alignment, box, source, rect):
    harness = _shown(Image(PNG, fit, alignment, modifiers=(Sized(*box),)))
    command = _command(harness)

    assert isinstance(command, ImageCommand)
    assert (command.source, command.rect) == (source, rect)
    assert command.handle.natural_size == (24, 16)
    assert (command.clip, command.opacity, command.transform) == (None, 1.0, (1.0, 1.0, 0.0, 0.0))


def test_an_empty_box_paints_nothing():
    harness = _shown(Image(PNG, modifiers=(Sized(0, 40),)))

    assert harness.renderer.last_display_list == ()


@pytest.mark.parametrize("boundary", [False, True], ids=["root", "repaint-boundary"])
def test_changing_the_source_repaints_with_the_new_handle(boundary):
    source = Signal(PNG)

    class Picture(Composite):
        def build(self, state):
            modifiers = (RepaintBoundary(),) if boundary else ()
            return Box(Image(source.value, modifiers=modifiers))

    harness = TestHarness(Picture())
    harness.turn()
    first = _command(harness).handle
    source.set(JPEG)
    harness.turn()

    assert _command(harness).handle != first
    source.set(PNG)
    harness.turn()
    assert _command(harness).handle == first


def test_image_intrinsics_are_its_natural_size():
    observed = []

    class Probe(CustomLayout):
        def measure_policy(self, ctx):
            (child,) = ctx.children
            observed.append(
                (
                    ctx.min_intrinsic_width(child),
                    ctx.max_intrinsic_width(child),
                    ctx.min_intrinsic_height(child),
                    ctx.max_intrinsic_height(child),
                )
            )
            size = ctx.measure(
                child, BoxConstraints(0, ctx.constraints.max_width, 0, ctx.constraints.max_height)
            )
            ctx.place(child, Offset())
            return size

    _shown(Probe(children=(Image(PNG),)))

    assert observed == [(24.0, 24.0, 16.0, 16.0)]


def _scene(*items, state=None, offset=None):
    child = Fragment(2, items)
    return SceneUpdate(
        SceneEntry(1),
        upserts=(Fragment(1, (SceneEntry(2, state or PaintState(), offset or Offset()),)), child),
    )


def test_reference_composer_places_retained_image_commands_in_order():
    handle = object()
    image = ImageCommand(handle, Rect(0, 0, 24, 16), Rect(2, 3, 12, 8), opacity=0.5)
    fill = Fill(Rect(0, 0, 4, 4))
    state = PaintState(clip=Rect(0, 0, 50, 50), opacity=0.5, transform=(2.0, 2.0, 1.0, 1.0))

    commands = ReferenceComposer().apply(_scene(fill, image, state=state, offset=Offset(10, 20)))

    assert [command.kind for command in commands] == ["fill", "image"]
    placed = commands[1]
    assert placed.handle is handle
    assert (placed.source, placed.rect) == (Rect(0, 0, 24, 16), Rect(12, 23, 12, 8))
    assert (placed.clip, placed.opacity) == (Rect(0, 0, 50, 50), 0.25)
    assert placed.transform == (2.0, 2.0, 1.0, 1.0)


@pytest.mark.parametrize(
    "source", [Rect(1e39, 0, 1, 1), Rect(0, 0, 1e39, 1)], ids=["origin", "extent"]
)
def test_reference_composer_rejects_source_rects_the_renderer_cannot_hold(source):
    with pytest.raises(RenderError):
        ReferenceComposer().apply(_scene(ImageCommand(object(), source, Rect(0, 0, 1, 1))))
