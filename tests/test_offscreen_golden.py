"""Solid-fill golden image, gated only under lavapipe.

Regenerate (inside the pinned Ubuntu 24.04 lavapipe container only):
    QUIPPY_REGEN_GOLDENS=1 QUIPPY_TEST_STRICT_VULKAN=1 pytest -m gpu tests/test_offscreen_golden.py
"""

import os
import struct
import zlib
from pathlib import Path

import pytest

from quippy.geometry import Rect
from quippy.rendering import Fill
from quippy.style import Color
from quippy.testing import OffscreenRenderer

GOLDEN = Path(__file__).parent / "golden" / "solid_fill.png"
WIDTH, HEIGHT = 64, 48

pytestmark = pytest.mark.harness

SCENE = (
    Fill(Rect(4, 4, 24, 16), color=Color.hex("#D32F2F")),
    Fill(Rect(16, 12, 24, 16), color=Color.hex("#1976D2"), opacity=0.5),
    Fill(Rect(34, 4, 26, 20), color=Color.hex("#388E3C"), clip=Rect(38, 8, 14, 30)),
    Fill(Rect(0, 0, 10, 6), color=Color.hex("#7B1FA280"), transform=(2.0, 2.0, 8.0, 30.0)),
)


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


@pytest.mark.gpu
def test_solid_fill_golden():
    background = Color.hex("#FAFAFA")

    with OffscreenRenderer(WIDTH, HEIGHT, background=background) as renderer:
        if renderer.renderer_info.device_type != "software":
            pytest.skip("goldens are gated only under lavapipe")
        renderer.render(SCENE)
        actual = renderer.readback_rgba()

    if os.environ.get("QUIPPY_REGEN_GOLDENS") == "1":
        _write_png(GOLDEN, WIDTH, HEIGHT, actual)
        pytest.skip(f"regenerated {GOLDEN.name}")

    width, height, expected = _read_png(GOLDEN)
    assert (width, height) == (WIDTH, HEIGHT)
    assert _within_tolerance(actual, expected)
