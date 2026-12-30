"""Native diagnostics exposed through ``quippy.testing`` without eager native loading."""

from __future__ import annotations

import importlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NativeDiagnostics:
    """Version diagnostics for the Python package and native extension."""

    package_version: str
    extension_version: str | None


def package_version() -> str:
    """Return the installed Python package version."""
    return str(importlib.import_module("quippy").__version__)


def extension_version() -> str | None:
    """Return the native extension version when it is installed."""
    try:
        native = importlib.import_module("quippy._native")
    except ModuleNotFoundError as error:
        if error.name != "quippy._native":
            raise
        return None
    return str(native.__version__)


def native_diagnostics() -> NativeDiagnostics:
    """Return both the package and extension version diagnostics."""
    return NativeDiagnostics(
        package_version=package_version(),
        extension_version=extension_version(),
    )
