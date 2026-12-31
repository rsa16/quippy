"""Rebuild the synthetic fallback fonts used by the glyph tests.

Every glyph is a plain box drawn here, so the fonts carry no third-party outlines
and their metrics are known exactly: one em wide, ascender 0.8, descender 0.2.

    uv run --with fonttools python tests/fonts/build_fixtures.py
"""

from pathlib import Path
from typing import Any

from fontTools.colorLib.builder import buildCOLR, buildCPAL  # type: ignore[import-not-found]  # run-only dep
from fontTools.fontBuilder import FontBuilder  # type: ignore[import-not-found]  # run-only dep
from fontTools.pens.ttGlyphPen import TTGlyphPen  # type: ignore[import-not-found]  # run-only dep

HERE = Path(__file__).parent
EM = 1000


def _box(left: int, bottom: int, right: int, top: int) -> Any:
    pen = TTGlyphPen(None)
    pen.moveTo((left, bottom))
    pen.lineTo((left, top))
    pen.lineTo((right, top))
    pen.lineTo((right, bottom))
    pen.closePath()
    return pen.glyph()


def _build(filename: str, family: str, glyphs: dict[str, Any], cmap: dict[int, str]) -> Any:
    glyphs = {".notdef": _box(100, 0, 900, 700), **glyphs}
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(list(glyphs))
    builder.setupCharacterMap(cmap)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (EM, 100) for name in glyphs})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    names = {
        "familyName": family,
        "styleName": "Regular",
        "psName": family.replace(" ", "") + "-Regular",
    }
    builder.setupNameTable(names)
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    # A fixed timestamp keeps rebuilds byte-identical.
    builder.font["head"].created = builder.font["head"].modified = 0
    builder.font.recalcTimestamp = False
    return builder


def main() -> None:
    # Hebrew alef, bet, gimel and two CJK ideographs.
    letters = {0x05D0: "alef", 0x05D1: "bet", 0x05D2: "gimel", 0x4E00: "one", 0x4E8C: "two"}
    text = _build(
        "quippy-fixture.ttf",
        "Quippy Fixture",
        {name: _box(100, 0, 900, 700) for name in letters.values()},
        letters,
    )
    text.save(HERE / "quippy-fixture.ttf")

    # A COLR emoji: a red square with a blue square inside it.
    emoji = _build(
        "quippy-fixture-emoji.ttf",
        "Quippy Fixture Emoji",
        {
            "grin": _box(100, 0, 900, 700),
            "grin.red": _box(100, 0, 900, 700),
            "grin.blue": _box(300, 200, 700, 500),
        },
        {0x1F600: "grin"},
    )
    emoji.font["COLR"] = buildCOLR({"grin": [("grin.red", 0), ("grin.blue", 1)]})
    emoji.font["CPAL"] = buildCPAL([[(1.0, 0.0, 0.0, 1.0), (0.0, 0.0, 1.0, 1.0)]])
    emoji.save(HERE / "quippy-fixture-emoji.ttf")


if __name__ == "__main__":
    main()
