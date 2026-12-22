"""Rendering package interface: display lists and backend outcomes."""

from .backend import PresentOutcome, RenderOutcome
from .display_list import DropShadow, Fill, UniformBorder

__all__ = [
    "DropShadow",
    "Fill",
    "PresentOutcome",
    "RenderOutcome",
    "UniformBorder",
]
