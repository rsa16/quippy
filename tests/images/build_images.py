"""Rebuild the images used by the image tests.

Each is four flat quadrants (red, green, blue, yellow), so crops and fits are
easy to tell apart. ``translucent.png`` is the same picture at half alpha in
its right half.

    uv run --with pillow python tests/images/build_images.py
"""

from pathlib import Path

from PIL import Image, ImageDraw  # type: ignore[import-not-found]  # run-only dep

HERE = Path(__file__).parent
WIDTH, HEIGHT = 24, 16


def _quadrants() -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image)
    for left, top, color in (
        (0, 0, "#D32F2F"),
        (12, 0, "#388E3C"),
        (0, 8, "#1976D2"),
        (12, 8, "#FBC02D"),
    ):
        draw.rectangle((left, top, left + 11, top + 7), fill=color)
    return image


def main() -> None:
    image = _quadrants()
    image.save(HERE / "quadrants.png")
    image.save(HERE / "quadrants.jpg", quality=95, subsampling=0)
    image.save(HERE / "progressive.jpg", quality=95, subsampling=0, progressive=True)

    translucent = image.convert("RGBA")
    translucent.paste((0, 0, 0, 0), (12, 0, WIDTH, 8))
    translucent.paste((251, 192, 45, 128), (12, 8, WIDTH, HEIGHT))
    translucent.save(HERE / "translucent.png")


if __name__ == "__main__":
    main()
