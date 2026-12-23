"""Test an app without opening a window.

``FakePlatformBackend`` supplies a clock you control and events you queue.
``RecordingRendererBackend`` saves the paint commands it receives.
``TestHarness`` starts an app with these fakes and lets a test advance one turn
at a time.

Usage:
    harness = TestHarness(App(MyWidget()))
    harness.turn()
    assert harness.last_display_list == ()
"""

from .fakes import (
    FakePlatformBackend,
    FixedLineBox,
    FixedShapedParagraph,
    FixedTextCall,
    FixedTextMeasurer,
    RecordingRendererBackend,
)
from .harness import HarnessCounters, TestHarness

__all__ = [
    "FakePlatformBackend",
    "FixedLineBox",
    "FixedShapedParagraph",
    "FixedTextCall",
    "FixedTextMeasurer",
    "HarnessCounters",
    "RecordingRendererBackend",
    "TestHarness",
]
