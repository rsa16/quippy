"""Public import surface and validated value-object checks."""

import pytest

pytestmark = pytest.mark.harness


def test_public_exports_and_app_seams():
    import quippy
    import quippy.testing

    from quippy import (
        App,
        Box,
        Color,
        Composite,
        Effect,
        Fill,
        Layout,
        Leaf,
        Signal,
        State,
        SurfaceStyle,
        Widget,
    )
    from quippy.geometry import Alignment, BoxConstraints, Offset, Rect, Size

    assert all(
        value is not None
        for value in (
            quippy.testing,
            App,
            Box,
            Color,
            Composite,
            Effect,
            Fill,
            Layout,
            Leaf,
            Signal,
            State,
            SurfaceStyle,
            Widget,
            Alignment,
            BoxConstraints,
            Offset,
            Rect,
            Size,
        )
    )

    platform = object()
    renderer = object()
    measurer = object()
    app = App(
        Box(),
        platform=platform,
        renderer=renderer,
        text_measurer=measurer,
    )
    assert app.platform is platform
    assert app.renderer is renderer
    assert app.text_measurer is measurer


def test_geometry_and_style_basics_are_validated_values():
    from quippy import Box, Color, SurfaceStyle
    from quippy.geometry import Alignment, BoxConstraints, Offset, Rect, Size

    size = Size(10, 20)
    offset = Offset(1, 2)
    rect = Rect(1, 2, 10, 20)
    constraints = BoxConstraints.tight(10, 20)
    assert constraints.constrain(size) == size
    assert constraints.has_tight_width
    assert constraints.has_tight_height
    assert rect == Rect(offset.x, offset.y, size.width, size.height)
    assert Alignment.center.x == 0.0
    assert Alignment.top_left.x == -1.0
    assert Alignment.bottom_right.y == 1.0

    color = Color(1.0, 0.5, 0.25, 0.5)
    assert color.a == 0.5
    assert Color.hex("#FF8000") == Color(1.0, 128 / 255, 0.0, 1.0)
    assert SurfaceStyle(fill=color).fill == color
    assert SurfaceStyle().fill is None

    with pytest.raises(ValueError):
        Color(1.5, 0, 0)
    with pytest.raises(ValueError):
        BoxConstraints(10, 5, 0, 10)
    with pytest.raises(ValueError):
        Size(-1, 0)
    with pytest.raises(ValueError):
        Alignment(2, 0)
    with pytest.raises(ValueError):
        SurfaceStyle(radius=-1)
    with pytest.raises(TypeError):
        Box(style=Color(1, 0, 0, 1))
    with pytest.raises(ValueError):
        Box(hit_slop=float("nan"))
    with pytest.raises(ValueError):
        Size(float("inf"), 0)
    with pytest.raises(ValueError):
        Rect(0, 0, -1, 0)

    from quippy import Fill

    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), radius=-1)
    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), opacity=2.0)
    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), transform=(0.0, 1.0, 0.0, 0.0))
