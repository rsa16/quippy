"""Accessibility semantics values and a read-only semantics tree.

Set ``Widget.semantics`` to a ``Semantics`` value. After each commit, the
runtime builds a read-only semantics tree. A widget with semantics is a leaf,
so its descendants aren't included.

Usage:
    Semantics(role=SemanticsRole.BUTTON, label="Play")
"""

from ._tree import SemanticsNode, SemanticsTree
from ._values import Semantics, SemanticsRole

__all__ = [
    "Semantics",
    "SemanticsNode",
    "SemanticsRole",
    "SemanticsTree",
]
