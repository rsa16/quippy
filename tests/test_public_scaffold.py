"""Public package interfaces, import policy, and validated value-object checks."""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

import quippy
import quippy.testing
from quippy import App
from quippy.geometry import Alignment, BoxConstraints, Offset, Rect, Size
from quippy.rendering import Fill
from quippy.style import Color, SurfaceStyle
from quippy.widgets import Box

pytestmark = pytest.mark.harness

PUBLIC_PACKAGE_INTERFACES = {
    "quippy.geometry": {
        "Alignment",
        "BoxConstraints",
        "CrossAxisAlignment",
        "Direction",
        "EdgeInsets",
        "EdgeInsetsDirectional",
        "MainAxisAlignment",
        "MainAxisSize",
        "Offset",
        "Rect",
        "Size",
    },
    "quippy.reactive": {"Computed", "Effect", "Signal", "batch", "untrack"},
    "quippy.style": {
        "UNSET",
        "Border",
        "Color",
        "InteractionState",
        "Shadow",
        "Style",
        "SurfaceStyle",
        "SurfaceStylePatch",
        "TextStyle",
        "TextStylePatch",
        "Typography",
        "resolve_style",
    },
    "quippy.semantics": {"Semantics", "SemanticsNode", "SemanticsRole", "SemanticsTree"},
    "quippy.rendering": {
        "DeviceLostError",
        "DropShadow",
        "Fill",
        "Fragment",
        "GlyphRun",
        "Image",
        "PaintState",
        "PresentOutcome",
        "ReferenceComposer",
        "RenderError",
        "RenderOutcome",
        "RendererBackend",
        "RendererClosedError",
        "RendererError",
        "RendererInfo",
        "RendererInitError",
        "RendererUnavailableError",
        "SceneEntry",
        "SceneUpdate",
        "UniformBorder",
    },
    "quippy.theme": {"ColorTokens", "SpacingTokens", "ThemeData", "TypographyTokens", "theme"},
    "quippy.widgets": {
        "Align",
        "Box",
        "Clip",
        "Column",
        "Composite",
        "CustomLayout",
        "DEFAULT_FONT_FAMILY",
        "Directionality",
        "FontConfig",
        "Image",
        "ImageFit",
        "Layout",
        "LayoutError",
        "Leaf",
        "MeasureContext",
        "MeasureResult",
        "Modifier",
        "NativeTextMeasurer",
        "Opacity",
        "Padding",
        "ParagraphOptions",
        "Positioned",
        "RepaintBoundary",
        "Row",
        "ShapedParagraph",
        "Size",
        "State",
        "Text",
        "TextAlign",
        "TextMeasurer",
        "TextOverflow",
        "Theme",
        "Transform",
        "Weight",
        "Widget",
    },
    "quippy.runtime": {"MutableCounters", "NodeSnapshot", "Runtime"},
    "quippy.platform": {"CloseEvent", "ResizeEvent", "ScaleEvent"},
    "quippy.testing": {
        "FakePlatformBackend",
        "FixedLineBox",
        "FixedShapedParagraph",
        "FixedTextCall",
        "FixedTextMeasurer",
        "HarnessCounters",
        "NativeDiagnostics",
        "OffscreenRenderer",
        "RecordingRendererBackend",
        "TestHarness",
        "extension_version",
        "native_diagnostics",
        "package_version",
        "strict_vulkan_required",
        "vulkan_adapter_available",
    },
}

PUBLIC_SUBMODULE_INTERFACES = {
    "quippy.style": {
        "color": {"Color"},
        "styles": {
            "UNSET",
            "Border",
            "InteractionState",
            "Shadow",
            "Style",
            "SurfaceStyle",
            "SurfaceStylePatch",
            "TextStyle",
            "TextStylePatch",
            "Typography",
            "resolve_style",
        },
    },
    "quippy.rendering": {
        "composer": {"ReferenceComposer"},
        "display_list": {
            "DropShadow",
            "Fill",
            "Fragment",
            "GlyphRun",
            "Image",
            "PaintState",
            "SceneEntry",
            "SceneUpdate",
            "UniformBorder",
        },
        "backend": {
            "DeviceLostError",
            "PresentOutcome",
            "RenderError",
            "RenderOutcome",
            "RendererBackend",
            "RendererClosedError",
            "RendererError",
            "RendererInfo",
            "RendererInitError",
            "RendererUnavailableError",
        },
    },
    "quippy.widgets": {
        "base": {"Composite", "Layout", "Leaf", "Widget"},
        "state": {"State"},
        "measure": {"MeasureContext", "MeasureResult"},
        "image": {"Image", "ImageFit"},
        "layout": {"Box", "Column", "CustomLayout", "Directionality", "LayoutError", "Row"},
        "modifiers": {
            "Align",
            "Clip",
            "Modifier",
            "Opacity",
            "Padding",
            "Positioned",
            "RepaintBoundary",
            "Size",
            "Transform",
            "Weight",
        },
        "text": {
            "DEFAULT_FONT_FAMILY",
            "FontConfig",
            "NativeTextMeasurer",
            "ParagraphOptions",
            "ShapedParagraph",
            "Text",
            "TextAlign",
            "TextMeasurer",
            "TextOverflow",
        },
        "theme": {"Theme"},
    },
    "quippy.runtime": {
        "runtime": {"Runtime"},
        "snapshots": {"MutableCounters", "NodeSnapshot"},
    },
    "quippy.platform": {
        "events": {"CloseEvent", "ResizeEvent", "ScaleEvent"},
    },
    "quippy.testing": {
        "fakes": {
            "FakePlatformBackend",
            "FixedLineBox",
            "FixedShapedParagraph",
            "FixedTextCall",
            "FixedTextMeasurer",
            "RecordingRendererBackend",
        },
        "harness": {"HarnessCounters", "TestHarness"},
        "native": {
            "NativeDiagnostics",
            "OffscreenRenderer",
            "extension_version",
            "native_diagnostics",
            "package_version",
            "strict_vulkan_required",
            "vulkan_adapter_available",
        },
    },
}

FORBIDDEN_PRIVATE_EXPORTS = {
    "quippy.geometry": ("LayoutError",),
    "quippy.reactive": (
        "build_scope",
        "discard_effects",
        "flush_effects",
        "has_pending_effects",
        "hook_scope",
        "layout_scope",
        "paint_scope",
        "values_equal",
    ),
    "quippy.runtime": ("PresentOutcome", "RenderOutcome"),
    "quippy.testing": ("CloseEvent", "ResizeEvent", "ScaleEvent"),
    "quippy.widgets": ("ComposeContext", "consume_composition"),
}

ALLOWED_PACKAGE_DEPENDENCIES = {
    "_internal": set(),
    "geometry": {"_internal"},
    "reactive": {"_internal"},
    "style": {"_internal", "geometry"},
    "theme": {"_internal", "reactive", "style"},
    "semantics": {"geometry"},
    "rendering": {"_internal", "geometry", "style"},
    "widgets": {
        "_internal",
        "geometry",
        "reactive",
        "style",
        "semantics",
        "rendering",
        "theme",
    },
    "platform": {"_internal", "geometry", "reactive"},
    "runtime": {
        "_internal",
        "geometry",
        "reactive",
        "style",
        "semantics",
        "rendering",
        "theme",
        "widgets",
        "platform",
    },
    "app": {
        "_internal",
        "geometry",
        "reactive",
        "style",
        "semantics",
        "rendering",
        "theme",
        "widgets",
        "platform",
        "runtime",
    },
    "testing": {
        "_internal",
        "geometry",
        "reactive",
        "style",
        "semantics",
        "rendering",
        "theme",
        "widgets",
        "platform",
        "runtime",
        "app",
    },
}

FEATURE_PACKAGES = ("style", "semantics", "rendering", "theme", "widgets", "platform")


def _absolute_import_parts(node: ast.ImportFrom, package_parts: tuple[str, ...]) -> tuple[str, ...]:
    if node.level:
        trim = node.level - 1
        base = package_parts[: len(package_parts) - trim] if trim else package_parts
        module_parts = tuple(node.module.split(".")) if node.module else ()
        return base + module_parts
    return tuple((node.module or "").split("."))


def _resolve_import_target(
    node: ast.Import | ast.ImportFrom, package_parts: tuple[str, ...]
) -> str | None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            parts = tuple(alias.name.split("."))
            if parts[0] == "quippy":
                return parts[1] if len(parts) > 1 else "app"
        return None

    full = _absolute_import_parts(node, package_parts)

    if not full or full[0] != "quippy":
        return None
    return full[1] if len(full) > 1 else "app"


def _module_imports(path: Path) -> set[str]:
    relative = path.relative_to(Path(__file__).resolve().parents[1] / "quippy")
    package_parts = ("quippy", *relative.parent.parts)
    tree = ast.parse(path.read_text())
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            target = _resolve_import_target(node, package_parts)
            if target is not None:
                targets.add(target)
    return targets


def _private_import_violations(path: Path) -> list[str]:
    package_root = Path(__file__).resolve().parents[1] / "quippy"
    relative = path.relative_to(package_root)
    owner = relative.parts[0] if len(relative.parts) > 1 else "app"
    package_parts = ("quippy", *relative.parent.parts)
    tree = ast.parse(path.read_text())
    violations: list[str] = []

    def check(full: tuple[str, ...], imported_name: str | None) -> None:
        if len(full) < 2 or full[0] != "quippy":
            return
        target = full[1]
        if target == owner:
            return
        if any(part.startswith("_") for part in full[1:]) and full != (
            "quippy",
            "_internal",
        ):
            violations.append(f"{relative}: {owner} imports private module {'.'.join(full)}")
        if imported_name is not None and imported_name.startswith("_"):
            violations.append(
                f"{relative}: {owner} imports private name {imported_name} from {'.'.join(full)}"
            )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                check(tuple(alias.name.split(".")), None)
        elif isinstance(node, ast.ImportFrom):
            full = _absolute_import_parts(node, package_parts)
            for alias in node.names:
                check(full, alias.name)
    return violations


def test_root_exports_only_app_and_version():
    assert set(quippy.__all__) == {"App", "__version__"}
    assert quippy.App is importlib.import_module("quippy.app").App
    assert isinstance(quippy.__version__, str)
    for legacy in (
        "Box",
        "Color",
        "Composite",
        "Fill",
        "Layout",
        "Leaf",
        "Signal",
        "State",
        "SurfaceStyle",
        "Widget",
    ):
        assert not hasattr(quippy, legacy)


def test_public_packages_export_exact_symbols_without_private_names():
    for package_name, expected in PUBLIC_PACKAGE_INTERFACES.items():
        package = importlib.import_module(package_name)
        assert set(package.__all__) == expected
        assert all(not name.startswith("_") for name in package.__all__)
        for symbol in expected:
            assert getattr(package, symbol) is not None

    for package_name, private_names in FORBIDDEN_PRIVATE_EXPORTS.items():
        package = importlib.import_module(package_name)
        for name in private_names:
            assert not hasattr(package, name)
            assert name not in package.__all__


def test_public_submodules_are_direct_and_reexported_by_package():
    for package_name, submodules in PUBLIC_SUBMODULE_INTERFACES.items():
        package = importlib.import_module(package_name)
        for submodule_name, expected in submodules.items():
            submodule = importlib.import_module(f"{package_name}.{submodule_name}")
            for symbol in expected:
                assert hasattr(submodule, symbol)
                assert hasattr(package, symbol)
                assert getattr(package, symbol) is getattr(submodule, symbol)


@pytest.mark.parametrize(
    "module_name",
    [
        "quippy.paint",
        "quippy.widget",
        "quippy._errors",
        "quippy._validation",
        "quippy._threading",
        "quippy.runtime._runtime",
    ],
)
def test_old_flat_module_paths_are_gone(module_name):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module_name)


def test_testing_import_does_not_load_native_or_adapter_code():
    script = (
        "import sys\n"
        "import quippy.testing\n"
        "loaded = set(sys.modules)\n"
        "forbidden = sorted(\n"
        "    name for name in loaded\n"
        "    if name == 'quippy._native'\n"
        "    or name.startswith('quippy._native.')\n"
        "    or name == 'quippy._adapters'\n"
        "    or name.startswith('quippy._adapters.')\n"
        "    or name == 'PySDL3'\n"
        "    or name.startswith('PySDL3.')\n"
        ")\n"
        "assert not forbidden, forbidden\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


def test_dependency_direction_is_one_way_and_production_never_imports_testing():
    package_root = Path(__file__).resolve().parents[1] / "quippy"
    violations: list[str] = []

    for path in sorted(package_root.rglob("*.py")):
        relative = path.relative_to(package_root)
        first = relative.parts[0]
        owner = first if len(relative.parts) > 1 else "app"
        allowed = ALLOWED_PACKAGE_DEPENDENCIES[owner]
        for target in _module_imports(path):
            if target == owner:
                continue
            if target not in allowed:
                violations.append(f"{relative}: {owner} imports {target}")
        violations.extend(_private_import_violations(path))

    assert not violations, "\n".join(violations)
    for feature_package in FEATURE_PACKAGES:
        assert feature_package in ALLOWED_PACKAGE_DEPENDENCIES
        assert not ({"runtime", "app", "testing"} & ALLOWED_PACKAGE_DEPENDENCIES[feature_package])
    for owner, dependencies in ALLOWED_PACKAGE_DEPENDENCIES.items():
        if owner != "testing":
            assert "testing" not in dependencies


def test_public_exports_and_app_seams():
    assert quippy.testing is not None
    assert App is not None
    assert all(
        value is not None
        for value in (
            Box,
            Color,
            Fill,
            SurfaceStyle,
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

    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), radius=-1)
    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), opacity=2.0)
    with pytest.raises(ValueError):
        Fill(Rect(0, 0, 10, 10), transform=(0.0, 1.0, 0.0, 0.0))
