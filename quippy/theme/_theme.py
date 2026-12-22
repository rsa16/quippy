"""Immutable theme token groups, built-in presets, and ambient theme access."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from .._internal import current_theme_provider, in_composition, non_negative
from ..style import Color, Typography

_DEFAULT_FAMILY = "Inter"
_UNSET: object = object()


def _check_fields(
    kwargs: dict[str, object],
    allowed: set[str],
) -> None:
    unknown = set(kwargs) - allowed

    if unknown:
        raise TypeError(f"unknown fields: {', '.join(sorted(unknown))}")


_LIGHT_COLORS = {
    "background": Color.hex("#FFFFFF"),
    "surface": Color.hex("#F5F5F5"),
    "surface_hover": Color.hex("#EAEAEA"),
    "surface_pressed": Color.hex("#DCDCDC"),
    "surface_disabled": Color.hex("#F0F0F0"),
    "text": Color.hex("#1A1A1A"),
    "text_muted": Color.hex("#666666"),
    "border": Color.hex("#D0D0D0"),
    "primary": Color.hex("#2563EB"),
    "on_primary": Color.hex("#FFFFFF"),
}

_BODY = Typography(_DEFAULT_FAMILY, 14.0, 400, False, 1.4, 0.0)
_TITLE = Typography(_DEFAULT_FAMILY, 20.0, 600, False, 1.25, 0.0)
_LABEL = Typography(_DEFAULT_FAMILY, 14.0, 600, False, 1.25, 0.0)
_CAPTION = Typography(_DEFAULT_FAMILY, 12.0, 400, False, 1.33, 0.0)


@dataclass(frozen=True, slots=True)
class ColorTokens:
    """Semantic color tokens for surfaces, text, borders, and primary actions."""

    background: Color = _LIGHT_COLORS["background"]
    surface: Color = _LIGHT_COLORS["surface"]
    surface_hover: Color = _LIGHT_COLORS["surface_hover"]
    surface_pressed: Color = _LIGHT_COLORS["surface_pressed"]
    surface_disabled: Color = _LIGHT_COLORS["surface_disabled"]
    text: Color = _LIGHT_COLORS["text"]
    text_muted: Color = _LIGHT_COLORS["text_muted"]
    border: Color = _LIGHT_COLORS["border"]
    primary: Color = _LIGHT_COLORS["primary"]
    on_primary: Color = _LIGHT_COLORS["on_primary"]

    def __post_init__(self) -> None:
        names = (
            "background",
            "surface",
            "surface_hover",
            "surface_pressed",
            "surface_disabled",
            "text",
            "text_muted",
            "border",
            "primary",
            "on_primary",
        )

        for name in names:
            if not isinstance(getattr(self, name), Color):
                raise TypeError(f"color token {name} must be a Color")

    def copy(self, **kwargs: object) -> ColorTokens:
        """Return a copy with selected color tokens replaced.

        Raises:
            TypeError: If an unknown token name is given or a value is not a ``Color``.
        """
        names = {
            "background",
            "surface",
            "surface_hover",
            "surface_pressed",
            "surface_disabled",
            "text",
            "text_muted",
            "border",
            "primary",
            "on_primary",
        }

        unknown = set(kwargs) - names

        if unknown:
            raise TypeError(f"unknown fields: {', '.join(sorted(unknown))}")

        values = {name: kwargs.get(name, getattr(self, name)) for name in names}

        return ColorTokens(
            background=cast(Color, values["background"]),
            surface=cast(Color, values["surface"]),
            surface_hover=cast(Color, values["surface_hover"]),
            surface_pressed=cast(Color, values["surface_pressed"]),
            surface_disabled=cast(Color, values["surface_disabled"]),
            text=cast(Color, values["text"]),
            text_muted=cast(Color, values["text_muted"]),
            border=cast(Color, values["border"]),
            primary=cast(Color, values["primary"]),
            on_primary=cast(Color, values["on_primary"]),
        )


@dataclass(frozen=True, slots=True)
class TypographyTokens:
    """Typography presets without baked-in colors."""

    body: Typography = _BODY
    title: Typography = _TITLE
    label: Typography = _LABEL
    caption: Typography = _CAPTION

    def __post_init__(self) -> None:
        for name in ("body", "title", "label", "caption"):
            if not isinstance(getattr(self, name), Typography):
                raise TypeError(f"typography token {name} must be a Typography")

    def copy(self, **kwargs: object) -> TypographyTokens:
        """Return a copy with selected typography presets replaced.

        Raises:
            TypeError: If an unknown token name is given or a value is not a
                ``Typography``.
        """
        names = {"body", "title", "label", "caption"}
        _check_fields(kwargs, names)

        return TypographyTokens(
            body=cast(Typography, kwargs.get("body", self.body)),
            title=cast(Typography, kwargs.get("title", self.title)),
            label=cast(Typography, kwargs.get("label", self.label)),
            caption=cast(Typography, kwargs.get("caption", self.caption)),
        )


@dataclass(frozen=True, slots=True)
class SpacingTokens:
    """Non-negative spacing increments used by structural modifiers and layout."""

    xs: float = 4.0
    sm: float = 8.0
    md: float = 12.0
    lg: float = 16.0
    xl: float = 24.0

    def __post_init__(self) -> None:
        for name in ("xs", "sm", "md", "lg", "xl"):
            object.__setattr__(
                self,
                name,
                non_negative(getattr(self, name), name),
            )

    def copy(self, **kwargs: object) -> SpacingTokens:
        """Return a copy with selected spacing tokens replaced.

        Raises:
            TypeError: If an unknown token name is given or a value is not numeric.
            ValueError: If a spacing value is negative, NaN, or infinite.
        """
        names = {"xs", "sm", "md", "lg", "xl"}
        _check_fields(kwargs, names)

        return SpacingTokens(
            xs=cast(float, kwargs.get("xs", self.xs)),
            sm=cast(float, kwargs.get("sm", self.sm)),
            md=cast(float, kwargs.get("md", self.md)),
            lg=cast(float, kwargs.get("lg", self.lg)),
            xl=cast(float, kwargs.get("xl", self.xl)),
        )


@dataclass(frozen=True, slots=True)
class ThemeData:
    """An immutable tree of color, typography, and spacing token groups."""

    colors: ColorTokens = field(default_factory=ColorTokens)
    typography: TypographyTokens = field(default_factory=TypographyTokens)
    spacing: SpacingTokens = field(default_factory=SpacingTokens)

    def __post_init__(self) -> None:
        if not isinstance(self.colors, ColorTokens):
            raise TypeError("theme colors must be ColorTokens")

        if not isinstance(self.typography, TypographyTokens):
            raise TypeError("theme typography must be TypographyTokens")

        if not isinstance(self.spacing, SpacingTokens):
            raise TypeError("theme spacing must be SpacingTokens")

    @classmethod
    def light(cls) -> ThemeData:
        """Return the built-in light theme preset."""
        return cls(
            colors=ColorTokens(),
            typography=TypographyTokens(),
            spacing=SpacingTokens(),
        )

    @classmethod
    def dark(cls) -> ThemeData:
        """Return the built-in dark theme preset."""
        return cls(
            colors=ColorTokens(
                background=Color.hex("#121212"),
                surface=Color.hex("#1E1E1E"),
                surface_hover=Color.hex("#2A2A2A"),
                surface_pressed=Color.hex("#353535"),
                surface_disabled=Color.hex("#242424"),
                text=Color.hex("#F2F2F2"),
                text_muted=Color.hex("#A0A0A0"),
                border=Color.hex("#3A3A3A"),
                primary=Color.hex("#60A5FA"),
                on_primary=Color.hex("#0B1220"),
            ),
            typography=TypographyTokens(),
            spacing=SpacingTokens(),
        )

    def copy(
        self,
        *,
        colors: ColorTokens | object = _UNSET,
        typography: TypographyTokens | object = _UNSET,
        spacing: SpacingTokens | object = _UNSET,
    ) -> ThemeData:
        """Return a copy with whole token groups replaced.

        Raises:
            TypeError: If a replacement has the wrong token-group type.
        """
        return ThemeData(
            colors=cast(ColorTokens, self.colors if colors is _UNSET else colors),
            typography=cast(
                TypographyTokens,
                self.typography if typography is _UNSET else typography,
            ),
            spacing=cast(SpacingTokens, self.spacing if spacing is _UNSET else spacing),
        )


def theme() -> ThemeData:
    """Return the active ambient theme during composition.

    Raises:
        RuntimeError: If called outside widget composition.
    """
    if not in_composition():
        raise RuntimeError("theme() may only be called during composition")

    provider = current_theme_provider()

    if provider is None:
        return ThemeData.light()

    value = provider()

    if not isinstance(value, ThemeData):
        raise TypeError("active theme provider must return ThemeData")

    return value
