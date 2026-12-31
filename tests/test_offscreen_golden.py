"""Golden images of shapes, effects, images and bundled-Inter text, gated only under lavapipe.

Regenerate (inside the pinned Ubuntu 24.04 lavapipe container only):
    QUIPPY_REGEN_GOLDENS=1 QUIPPY_TEST_STRICT_VULKAN=1 pytest -m gpu tests/test_offscreen_golden.py
"""

import os
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from quippy.geometry import Alignment, Offset, Rect
from quippy.rendering import DropShadow, Fill, GlyphRun, Image, PaintState, UniformBorder
from quippy.runtime import Runtime
from quippy.style import Color
from quippy.testing import OffscreenRenderer
from quippy.widgets import Box, FontConfig, ImageFit, Size, TextAlign, TextOverflow
from quippy.widgets import Image as ImageWidget

GOLDENS = Path(__file__).parent / "golden"
IMAGES = Path(__file__).parent / "images"
WIDTH, HEIGHT = 64, 48

pytestmark = pytest.mark.harness

RED = Color.hex("#D32F2F")
BLUE = Color.hex("#1976D2")
GREEN = Color.hex("#388E3C")
PURPLE = Color.hex("#7B1FA280")
BLACK = Color.hex("#000000")
SHADE = Color.hex("#00000080")

SCENES = {
    "solid_fill": (
        Fill(Rect(4, 4, 24, 16), color=RED),
        Fill(Rect(16, 12, 24, 16), color=BLUE, opacity=0.5),
        Fill(Rect(34, 4, 26, 20), color=GREEN, clip=Rect(38, 8, 14, 30)),
        Fill(Rect(0, 0, 10, 6), color=PURPLE, transform=(2.0, 2.0, 8.0, 30.0)),
    ),
    "rounded_fill": (
        Fill(Rect(3, 3, 28, 20), radius=6, color=RED),
        Fill(Rect(36, 3, 24, 24), radius=100, color=BLUE),
        Fill(Rect(3.5, 28.25, 27.5, 15.5), radius=3.5, color=GREEN),
        Fill(Rect(38, 32, 20, 9), radius=20, color=BLACK),
    ),
    "border": (
        UniformBorder(Rect(3, 3, 26, 18), width=1, color=BLACK),
        UniformBorder(Rect(34, 3, 26, 18), radius=8, width=3, color=RED),
        UniformBorder(Rect(3, 26, 26, 18), radius=2, width=6, color=BLUE),
        Fill(Rect(34, 26, 26, 18), radius=9, color=GREEN),
        UniformBorder(Rect(34, 26, 26, 18), radius=9, width=1.5, color=BLACK),
    ),
    "shadow": (
        DropShadow(Rect(6, 5, 22, 14), 4, Offset(2, 3), 4, BLACK),
        Fill(Rect(6, 5, 22, 14), radius=4, color=Color.hex("#FFFFFF")),
        DropShadow(Rect(38, 6, 18, 14), 0, Offset(3, 3), 0, SHADE),
        DropShadow(Rect(8, 30, 20, 8), 4, Offset(), 8, RED),
        DropShadow(Rect(40, 30, 14, 10), 5, Offset(-4, -2), 1.5, BLUE),
    ),
    "clip": (
        DropShadow(Rect(6, 6, 20, 16), 4, Offset(4, 4), 5, BLACK, clip=Rect(0, 0, 28, 24)),
        Fill(Rect(6, 6, 20, 16), radius=6, color=RED, clip=Rect(10, 0, 40, 18)),
        UniformBorder(Rect(34, 6, 24, 30), 10, 3, BLUE, clip=Rect(40.5, 10.5, 30, 20)),
        Fill(Rect(4, 28, 24, 16), radius=8, color=GREEN, clip=Rect(50, 50, 4, 4)),
    ),
    "transform": (
        Fill(Rect(0, 0, 12, 10), radius=4, color=RED, transform=(2.0, 1.0, 3.0, 3.0)),
        UniformBorder(Rect(0, 0, 8, 14), 4, 2, BLUE, transform=(3.0, 1.5, 34.0, 3.0)),
        DropShadow(Rect(0, 0, 8, 6), 2, Offset(1, 1), 2, BLACK, transform=(2.5, 2.0, 5.0, 24.0)),
        Fill(Rect(0, 0, 8, 6), radius=2, color=GREEN, transform=(2.5, 2.0, 5.0, 24.0)),
        Fill(Rect(10, 8, 20, 16), radius=6, color=BLACK, transform=(0.5, 0.5, 40.0, 30.0)),
    ),
    "opacity": (
        Fill(Rect(4, 4, 30, 24), radius=6, color=RED, opacity=0.5),
        Fill(Rect(18, 14, 30, 24), radius=6, color=BLUE, opacity=0.5),
        UniformBorder(Rect(10, 8, 44, 34), 10, 4, BLACK, opacity=0.25),
        DropShadow(Rect(40, 4, 18, 14), 4, Offset(0, 2), 4, BLACK, opacity=0.5),
        Fill(Rect(40, 4, 18, 14), radius=4, color=PURPLE, opacity=0.5),
    ),
    "order": (
        DropShadow(Rect(8, 6, 30, 22), 5, Offset(3, 3), 4, BLACK),
        Fill(Rect(8, 6, 30, 22), radius=5, color=RED),
        UniformBorder(Rect(8, 6, 30, 22), 5, 3, BLACK),
        DropShadow(Rect(22, 16, 30, 22), 5, Offset(-3, -3), 4, BLACK),
        Fill(Rect(22, 16, 30, 22), radius=5, color=BLUE),
        UniformBorder(Rect(22, 16, 30, 22), 5, 3, GREEN),
        Fill(Rect(2, 22, 26, 20), radius=8, color=PURPLE),
    ),
}


TEXT_WIDTH, TEXT_HEIGHT = 128, 100
PARAGRAPH = "Quippy draws shaped text with bundled Inter glyphs on every line."

# Layout options and the paint state of each text golden.
TEXT_SCENES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "text_wrapped": ({}, {}),
    "text_centered": ({"align": TextAlign.CENTER}, {}),
    "text_right": ({"align": TextAlign.END}, {}),
    "text_ellipsis": ({"max_lines": 2}, {}),
    "text_clipped": (
        {"max_lines": 3, "overflow": TextOverflow.CLIP},
        {"clip": Rect(6, 8, 90, 30)},
    ),
}


def _text_commands(renderer: OffscreenRenderer, name: str) -> tuple[object, ...]:
    layout, paint = TEXT_SCENES[name]
    probe = renderer.text_engine.layout(PARAGRAPH, size=13.0, width=116.0, **layout)
    return (GlyphRun(probe.paragraph, Offset(6, 4), BLACK, **paint),)


# Widget placements: fit, alignment, box size and where the box goes.
FITS = tuple(
    (fit, alignment, size, Offset(2 + 24 * column, top))
    for alignment, size, top in (
        (Alignment.center, (20, 20), 2),
        (Alignment.bottom_right, (20, 11), 30),
    )
    for column, fit in enumerate(ImageFit)
)


def _placed_images(renderer: OffscreenRenderer, path: Path) -> tuple[object, ...]:
    """What the ``Image`` widget paints for each of ``FITS``, on ``renderer``'s store."""
    commands: list[object] = []

    for fit, alignment, size, offset in FITS:
        image = ImageWidget(path, fit, alignment, modifiers=(Size(*size),))
        runtime = Runtime(
            platform=None, renderer=None, text_measurer=None, image_store=renderer.image_store
        )
        runtime.mount(Box(image))
        runtime.layout()
        (painted,) = runtime.paint()
        runtime.unmount()
        box = Fill(Rect(offset.x, offset.y, *size), color=SHADE)
        placed = PaintState().flatten_command(painted, delta=offset)
        commands += [box, placed]

    return tuple(commands)


def _composed_images(renderer: OffscreenRenderer) -> tuple[object, ...]:
    handle = renderer.image_store.decode(IMAGES / "quadrants.png")
    full = Rect(0, 0, 24, 16)
    return (
        Image(handle, full, Rect(2, 2, 36, 24), clip=Rect(8, 6, 24, 16)),
        Image(handle, full, Rect(0, 0, 12, 8), transform=(2.5, 1.5, 42.0, 4.0)),
        Image(handle, full, Rect(4, 30, 24, 16), opacity=0.4),
        Image(handle, Rect(6, 4, 12, 8), Rect(40.5, 24.25, 50, 20)),
    )


def _interleaved(renderer: OffscreenRenderer) -> tuple[object, ...]:
    store = renderer.image_store
    photo = store.decode(IMAGES / "quadrants.jpg")
    translucent = store.decode(IMAGES / "translucent.png")
    probe = renderer.text_engine.layout("Image order", size=16.0)
    full = Rect(0, 0, 24, 16)
    return (
        Fill(Rect(4, 4, 70, 44), radius=8, color=PURPLE),
        Image(photo, full, Rect(10, 10, 48, 32)),
        GlyphRun(probe.paragraph, Offset(14, 14), BLACK),
        Image(translucent, full, Rect(36, 18, 54, 36)),
        UniformBorder(Rect(30, 14, 40, 30), 6, 2, BLACK),
        GlyphRun(probe.paragraph, Offset(14, 32), GREEN),
    )


IMAGE_SCENES: dict[str, Callable[[OffscreenRenderer], tuple[object, ...]]] = {
    "image_fit_png": lambda renderer: _placed_images(renderer, IMAGES / "quadrants.png"),
    "image_fit_jpeg": lambda renderer: _placed_images(renderer, IMAGES / "progressive.jpg"),
    "image_composed": _composed_images,
    "image_interleaved": _interleaved,
}


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _write_png(path: Path, width: int, height: int, rgba: bytes) -> None:
    rows = b"".join(b"\0" + rgba[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows, 9))
        + _chunk(b"IEND", b"")
    )


def _read_png(path: Path) -> tuple[int, int, bytes]:
    """Read a PNG written by ``_write_png`` (8-bit RGBA, unfiltered rows)."""
    data = path.read_bytes()
    width, height = struct.unpack(">II", data[16:24])
    offset, compressed = 8, b""

    while offset < len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        if data[offset + 4 : offset + 8] == b"IDAT":
            compressed += data[offset + 8 : offset + 8 + length]
        offset += length + 12

    rows = zlib.decompress(compressed)
    stride = width * 4 + 1
    assert all(rows[y * stride] == 0 for y in range(height)), "golden rows must be unfiltered"
    return width, height, b"".join(rows[y * stride + 1 : (y + 1) * stride] for y in range(height))


def _within_tolerance(actual: bytes, expected: bytes) -> bool:
    """Mean <= 1/255, >= 99.5% of pixels within 8/255, none above 16/255 (RGB)."""
    differences = [
        [abs(actual[start + c] - expected[start + c]) for c in range(3)]
        for start in range(0, len(expected), 4)
    ]
    worst = [max(pixel) for pixel in differences]
    mean = sum(map(sum, differences)) / (len(differences) * 3)
    close = sum(value <= 8 for value in worst) / len(worst)
    return len(actual) == len(expected) and mean <= 1.0 and close >= 0.995 and max(worst) <= 16


def test_golden_tolerance_rejects_each_kind_of_drift():
    expected = bytes(400 * 4)

    def drifted(pixels: int, amount: int) -> bytes:
        return bytes((amount, amount, amount, 0)) * pixels + bytes((400 - pixels) * 4)

    assert _within_tolerance(drifted(2, 16), expected)
    assert not _within_tolerance(drifted(1, 17), expected)
    assert not _within_tolerance(drifted(3, 9), expected)
    assert not _within_tolerance(drifted(400, 2), expected)


def _check_golden(
    name: str,
    width: int,
    height: int,
    commands: Callable[[OffscreenRenderer], tuple[object, ...]],
) -> None:
    """Compare the frame ``commands(renderer)`` draws with the stored golden."""
    golden = GOLDENS / f"{name}.png"
    background = Color.hex("#FAFAFA")
    fonts = FontConfig(system_fonts=False)

    with OffscreenRenderer(width, height, background=background, font_config=fonts) as renderer:
        if renderer.renderer_info.device_type != "software":
            pytest.skip("goldens are gated only under lavapipe")
        renderer.render(commands(renderer))
        actual = renderer.readback_rgba()

    if os.environ.get("QUIPPY_REGEN_GOLDENS") == "1":
        _write_png(golden, width, height, actual)
        pytest.skip(f"regenerated {golden.name}")

    golden_width, golden_height, expected = _read_png(golden)
    assert (golden_width, golden_height) == (width, height)
    assert _within_tolerance(actual, expected)


@pytest.mark.gpu
@pytest.mark.parametrize("name", list(SCENES))
def test_shape_golden(name):
    _check_golden(name, WIDTH, HEIGHT, lambda _: SCENES[name])


@pytest.mark.gpu
@pytest.mark.parametrize("name", list(TEXT_SCENES))
def test_text_golden(name):
    _check_golden(name, TEXT_WIDTH, TEXT_HEIGHT, lambda renderer: _text_commands(renderer, name))


@pytest.mark.gpu
@pytest.mark.parametrize("name", list(IMAGE_SCENES))
def test_image_golden(name):
    _check_golden(name, 96, 56, IMAGE_SCENES[name])
