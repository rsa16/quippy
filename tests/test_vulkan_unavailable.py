"""Behavior without a Vulkan driver; runs on any host with the native extension."""

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.harness


def test_missing_vulkan_driver_raises_an_actionable_error():
    script = (
        "from quippy.rendering import RendererUnavailableError\n"
        "from quippy.testing import OffscreenRenderer, vulkan_adapter_available\n"
        "assert vulkan_adapter_available() is False\n"
        "try:\n"
        "    OffscreenRenderer(4, 4)\n"
        "except RendererUnavailableError as error:\n"
        "    message = str(error)\n"
        "    assert 'libvulkan1' in message, message\n"
        "    assert 'no CPU or GL fallback' in message, message\n"
        "else:\n"
        "    raise AssertionError('renderer was created without a driver')\n"
    )
    environment = {
        **os.environ,
        "VK_DRIVER_FILES": "/nonexistent/icd.json",
        "VK_ICD_FILENAMES": "/nonexistent/icd.json",
    }

    subprocess.run([sys.executable, "-c", script], check=True, env=environment)
