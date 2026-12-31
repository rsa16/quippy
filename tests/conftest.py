"""Shared fixtures, and skipping GPU tests on hosts that cannot create a renderer."""

from functools import cache

import pytest

from quippy.geometry import Offset, Rect
from quippy.rendering import (
    DropShadow,
    Fill,
    Fragment,
    PaintState,
    RendererError,
    SceneEntry,
    SceneUpdate,
    UniformBorder,
)
from quippy.testing import OffscreenRenderer, strict_vulkan_required


@cache
def _renderer_unavailable_reason() -> str | None:
    try:
        OffscreenRenderer(1, 1).close()
    except RendererError as error:
        return str(error)
    return None


def pytest_runtest_setup(item: pytest.Item) -> None:
    if not item.get_closest_marker("gpu") or strict_vulkan_required():
        return

    reason = _renderer_unavailable_reason()
    if reason is not None:
        pytest.skip(f"{reason} (QUIPPY_TEST_STRICT_VULKAN=1 makes this a failure)")


def _scaled(scale: float) -> PaintState:
    return PaintState(transform=(scale, scale, 0.0, 0.0))


# Updates whose values are valid Python but do not survive the f32 wire.
_OVERFLOWS: dict[str, tuple[Fill | UniformBorder | DropShadow, PaintState, Offset]] = {
    "rect": (Fill(Rect(1e39, 0, 1, 1)), PaintState(), Offset()),
    "scale-underflow": (Fill(Rect(0, 0, 1, 1)), _scaled(1e-50), Offset()),
    "offset": (Fill(Rect(0, 0, 1, 1)), PaintState(), Offset(1e39, 0)),
    "composed-f32": (
        Fill(Rect(0, 0, 1, 1), transform=(1e30, 1.0, 0.0, 0.0)),
        _scaled(1e30),
        Offset(),
    ),
    "composed-f64": (
        Fill(Rect(0, 0, 1, 1), transform=(1e38, 1.0, 0.0, 0.0)),
        _scaled(1e38),
        Offset(),
    ),
    "border-width-underflow": (
        UniformBorder(Rect(0, 0, 1, 1), width=1e-50),
        PaintState(),
        Offset(),
    ),
    "shadow-offset": (
        DropShadow(Rect(3e38, 0, 1, 1), offset=Offset(3e38, 0)),
        PaintState(),
        Offset(),
    ),
    "shadow-blur": (DropShadow(Rect(0, 0, 1, 1), blur=2e38), PaintState(), Offset()),
    "mapped-shadow": (
        DropShadow(Rect(0, 0, 1, 1), offset=Offset(1e38, 0)),
        _scaled(10.0),
        Offset(),
    ),
    "mapped-rect": (
        Fill(Rect(-3e38, 0, 3e38, 8), transform=(10.0, 1.0, 0.0, 0.0)),
        PaintState(),
        Offset(),
    ),
}


@pytest.fixture(params=list(_OVERFLOWS))
def overflowing_update(request: pytest.FixtureRequest) -> SceneUpdate:
    command, state, offset = _OVERFLOWS[request.param]
    return SceneUpdate(SceneEntry(1, state, offset), upserts=(Fragment(1, (command,)),))
