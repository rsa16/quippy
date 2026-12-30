"""Build the native extension and copy it into the Python package for tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Build the native extension and install it into the package."""
    subprocess.run(
        ["cargo", "build", "--workspace", "--release"],
        cwd=ROOT,
        check=True,
    )
    built = ROOT / "target" / "release" / "lib_native.so"
    destination = ROOT / "quippy" / "_native.abi3.so"
    shutil.copy2(built, destination)
    print(f"installed {destination.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
