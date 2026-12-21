"""Platform package interface / window events."""

from .events import CloseEvent, ResizeEvent, ScaleEvent

__all__ = [
    "CloseEvent",
    "ResizeEvent",
    "ScaleEvent",
]
