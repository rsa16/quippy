"""Immutable style values, authoring patches, and interaction resolution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol, cast, overload

from .._internal import current_theme_provider, finite, in_composition, non_negative
from ..geometry import Offset
from .color import Color


class Style:
    """Base class for immutable style values."""

    def measure_projection(self) -> object:
        """Return the style fields that affect measurement."""
        return None


class _UnsetType:
    """Sentinel type meaning a patch field inherits from the preceding layer."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Final[_UnsetType] = _UnsetType()


@dataclass(frozen=True, slots=True)
class Typography:
    """Font family, size, weight, style, line height, and letter spacing."""

    family: str
    size: float
    weight: int = 400
    italic: bool = False
    line_height: float = 1.4
    letter_spacing: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.family, str):
            raise TypeError("typography family must be a string")
        if not self.family.strip():
            raise ValueError("typography family must be non-empty")

        size = finite(self.size, "size")
        if size <= 0.0:
            raise ValueError("typography size must be positive")

        if isinstance(self.weight, bool) or not isinstance(self.weight, int):
            raise TypeError("typography weight must be an int")
        if not 1 <= self.weight <= 1000:
            raise ValueError("typography weight must be in [1, 1000]")

        if not isinstance(self.italic, bool):
            raise TypeError("typography italic must be a bool")

        line_height = finite(self.line_height, "line_height")
        if line_height <= 0.0:
            raise ValueError("typography line_height must be positive")

        object.__setattr__(self, "size", size)
        object.__setattr__(self, "line_height", line_height)
        object.__setattr__(self, "letter_spacing", finite(self.letter_spacing, "letter_spacing"))


@dataclass(frozen=True, slots=True)
class Border:
    """A positive-width border stroke in a single color."""

    width: float
    color: Color

    def __post_init__(self) -> None:
        width = finite(self.width, "width")
        if width <= 0.0:
            raise ValueError("border width must be positive")
        if not isinstance(self.color, Color):
            raise TypeError("border color must be a Color")

        object.__setattr__(self, "width", width)


@dataclass(frozen=True, slots=True)
class Shadow:
    """A non-negative blur radius, offset, and color for a drop shadow."""

    offset: Offset
    blur: float
    color: Color

    def __post_init__(self) -> None:
        if not isinstance(self.offset, Offset):
            raise TypeError("shadow offset must be an Offset")
        if not isinstance(self.color, Color):
            raise TypeError("shadow color must be a Color")

        object.__setattr__(self, "blur", non_negative(self.blur, "blur"))


@dataclass(frozen=True, slots=True)
class SurfaceStyle(Style):
    """Paint settings for a container's background."""

    fill: Color | None = None
    border: Border | None = None
    radius: float = 0.0
    shadow: Shadow | None = None

    def __post_init__(self) -> None:
        if self.fill is not None and not isinstance(self.fill, Color):
            raise TypeError("fill must be a Color or None")
        if self.border is not None and not isinstance(self.border, Border):
            raise TypeError("border must be a Border or None")
        if self.shadow is not None and not isinstance(self.shadow, Shadow):
            raise TypeError("shadow must be a Shadow or None")

        object.__setattr__(self, "radius", non_negative(self.radius, "radius"))

    def copy(self, **kwargs: object) -> SurfaceStyle:
        """Make a copy with the given fields changed."""
        unknown = set(kwargs) - {"fill", "border", "radius", "shadow"}
        if unknown:
            raise TypeError(f"unknown style fields: {', '.join(sorted(unknown))}")

        fill = cast(Color | None, kwargs.get("fill", self.fill))
        border = cast(Border | None, kwargs.get("border", self.border))
        radius = cast(float, kwargs.get("radius", self.radius))
        shadow = cast(Shadow | None, kwargs.get("shadow", self.shadow))

        return SurfaceStyle(fill=fill, border=border, radius=radius, shadow=shadow)


@dataclass(frozen=True, slots=True)
class TextStyle(Style):
    """Text font and color. Missing values come from the theme."""

    font: Typography | None = None
    color: Color | None = None

    def __post_init__(self) -> None:
        if self.font is not None and not isinstance(self.font, Typography):
            raise TypeError("font must be a Typography or None")
        if self.color is not None and not isinstance(self.color, Color):
            raise TypeError("color must be a Color or None")

    def copy(self, **kwargs: object) -> TextStyle:
        """Return a copy with the given fields changed.

        Raises:
            TypeError: If a field name is unknown or a replacement has the wrong type.
            ValueError: If ``font`` or ``color`` is ``None``. Use ``TextStylePatch``
                to clear a field.
        """
        unknown = set(kwargs) - {"font", "color"}
        if unknown:
            raise TypeError(f"unknown style fields: {', '.join(sorted(unknown))}")

        font = cast(Typography | None, kwargs.get("font", self.font))
        color = cast(Color | None, kwargs.get("color", self.color))
        if font is None:
            raise ValueError("complete TextStyle requires a non-None font")
        if color is None:
            raise ValueError("complete TextStyle requires a non-None color")

        return TextStyle(font=font, color=color)

    def measure_projection(self) -> object:
        """Font metrics affect measurement; color does not."""
        return self.font


@dataclass(frozen=True, slots=True)
class SurfaceStylePatch:
    """A partial surface style layered over a complete one."""

    fill: Color | _UnsetType | None = UNSET
    border: Border | _UnsetType | None = UNSET
    radius: float | _UnsetType = UNSET
    shadow: Shadow | _UnsetType | None = UNSET

    def __post_init__(self) -> None:
        if self.fill is not UNSET and self.fill is not None and not isinstance(self.fill, Color):
            raise TypeError("fill must be a Color, None, or UNSET")
        if (
            self.border is not UNSET
            and self.border is not None
            and not isinstance(self.border, Border)
        ):
            raise TypeError("border must be a Border, None, or UNSET")
        if (
            self.shadow is not UNSET
            and self.shadow is not None
            and not isinstance(self.shadow, Shadow)
        ):
            raise TypeError("shadow must be a Shadow, None, or UNSET")
        if self.radius is not UNSET:
            object.__setattr__(
                self,
                "radius",
                non_negative(cast(float, self.radius), "radius"),
            )


@dataclass(frozen=True, slots=True)
class TextStylePatch:
    """A partial text style layered over a complete one.

    Explicit ``None`` resets that field to the active theme default.
    """

    font: Typography | _UnsetType | None = UNSET
    color: Color | _UnsetType | None = UNSET

    def __post_init__(self) -> None:
        if (
            self.font is not UNSET
            and self.font is not None
            and not isinstance(self.font, Typography)
        ):
            raise TypeError("font must be a Typography, None, or UNSET")
        if self.color is not UNSET and self.color is not None and not isinstance(self.color, Color):
            raise TypeError("color must be a Color, None, or UNSET")


@dataclass(frozen=True, slots=True)
class InteractionState:
    """Component-owned hover, pressed, and disabled flags for style variants."""

    hovered: bool = False
    pressed: bool = False
    disabled: bool = False

    def __post_init__(self) -> None:
        for name in ("hovered", "pressed", "disabled"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"interaction state {name} must be a bool")


_FALLBACK_BODY = Typography("Inter", 14.0, 400, False, 1.4, 0.0)
_FALLBACK_TEXT_COLOR = Color.hex("#1A1A1A")


class _TypographyTokensLike(Protocol):
    """The ambient theme typography fields needed for text defaults."""

    @property
    def body(self) -> Typography: ...


class _ColorTokensLike(Protocol):
    """The ambient theme color fields needed for text defaults."""

    @property
    def text(self) -> Color: ...


class _ThemeLike(Protocol):
    """The ambient theme shape needed to resolve text defaults."""

    @property
    def typography(self) -> _TypographyTokensLike: ...

    @property
    def colors(self) -> _ColorTokensLike: ...


def _theme_text_defaults() -> tuple[Typography, Color]:
    if in_composition():
        provider = current_theme_provider()
        if provider is not None:
            data = cast(_ThemeLike, provider())
            return data.typography.body, data.colors.text

    return _FALLBACK_BODY, _FALLBACK_TEXT_COLOR


@overload
def resolve_style(
    normal: SurfaceStyle,
    state: InteractionState,
    *,
    hover: SurfaceStylePatch | None = None,
    pressed: SurfaceStylePatch | None = None,
    disabled: SurfaceStylePatch | None = None,
) -> SurfaceStyle: ...


@overload
def resolve_style(
    normal: TextStyle,
    state: InteractionState,
    *,
    hover: TextStylePatch | None = None,
    pressed: TextStylePatch | None = None,
    disabled: TextStylePatch | None = None,
) -> TextStyle: ...


def resolve_style(
    normal: SurfaceStyle | TextStyle,
    state: InteractionState,
    *,
    hover: SurfaceStylePatch | TextStylePatch | None = None,
    pressed: SurfaceStylePatch | TextStylePatch | None = None,
    disabled: SurfaceStylePatch | TextStylePatch | None = None,
) -> SurfaceStyle | TextStyle:
    """Apply active interaction patches to a complete style.

    Patches are applied in ``normal -> hover -> pressed -> disabled`` order.
    Each later patch overrides only the fields it sets, so disabled values win
    over pressed values, which win over hover values. The inputs are not changed.
    A cleared text field is filled from the theme.

    Raises:
        TypeError: If ``state``, ``normal``, or a supplied patch has the wrong type.
    """
    if not isinstance(state, InteractionState):
        raise TypeError("state must be an InteractionState")

    if isinstance(normal, SurfaceStyle):
        patches = (hover, pressed, disabled)
        for patch in patches:
            if patch is not None and not isinstance(patch, SurfaceStylePatch):
                raise TypeError("SurfaceStyle requires SurfaceStylePatch variants")

        fill = normal.fill
        border = normal.border
        radius = normal.radius
        shadow = normal.shadow
        for active, patch in (
            (state.hovered, cast(SurfaceStylePatch | None, hover)),
            (state.pressed, cast(SurfaceStylePatch | None, pressed)),
            (state.disabled, cast(SurfaceStylePatch | None, disabled)),
        ):
            if not active or patch is None:
                continue
            if patch.fill is not UNSET:
                fill = cast(Color | None, patch.fill)
            if patch.border is not UNSET:
                border = cast(Border | None, patch.border)
            if patch.radius is not UNSET:
                radius = cast(float, patch.radius)
            if patch.shadow is not UNSET:
                shadow = cast(Shadow | None, patch.shadow)

        return SurfaceStyle(fill=fill, border=border, radius=radius, shadow=shadow)

    if isinstance(normal, TextStyle):
        patches = (hover, pressed, disabled)
        for patch in patches:
            if patch is not None and not isinstance(patch, TextStylePatch):
                raise TypeError("TextStyle requires TextStylePatch variants")

        font = normal.font
        color = normal.color
        reset_font = False
        reset_color = False
        for active, patch in (
            (state.hovered, cast(TextStylePatch | None, hover)),
            (state.pressed, cast(TextStylePatch | None, pressed)),
            (state.disabled, cast(TextStylePatch | None, disabled)),
        ):
            if not active or patch is None:
                continue
            if patch.font is not UNSET:
                if patch.font is None:
                    reset_font = True
                else:
                    font = cast(Typography, patch.font)
                    reset_font = False
            if patch.color is not UNSET:
                if patch.color is None:
                    reset_color = True
                else:
                    color = cast(Color, patch.color)
                    reset_color = False

        if font is None or color is None or reset_font or reset_color:
            default_font, default_color = _theme_text_defaults()
            if font is None or reset_font:
                font = default_font
            if color is None or reset_color:
                color = default_color

        return TextStyle(font=font, color=color)

    raise TypeError("normal must be a SurfaceStyle or TextStyle")
