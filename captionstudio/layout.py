"""Text layout and font resolution.

Everything here is mirrored by web/editor.js so the canvas preview in the editor
matches the rendered video exactly. Change one, change the other.
"""

import re
from pathlib import Path

from PIL import ImageFont

FONT_DIRS = [
    Path("/System/Library/Fonts/Supplemental"),
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
    Path.home() / "Library" / "Fonts",
]

STYLE_TOKENS = {"bold", "italic", "oblique", "regular"}
_INDEX = None


def _scan():
    """Map (family, bold, italic) -> font file.

    Only .ttf/.otf: a .ttc holds several faces and needs an index, and the
    families it contains would not reliably resolve in the browser preview
    either. The Supplemental directory covers the useful families.
    """
    index = {}
    for directory in FONT_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() not in (".ttf", ".otf"):
                continue
            words = re.split(r"[\s_-]+", path.stem)
            bold = italic = False
            while words and words[-1].lower() in STYLE_TOKENS:
                token = words.pop().lower()
                bold |= token == "bold"
                italic |= token in ("italic", "oblique")
            if not words:
                continue
            index.setdefault((" ".join(words), bold, italic), path)
    return index


def font_index():
    global _INDEX
    if _INDEX is None:
        _INDEX = _scan()
    return _INDEX


def families():
    """Installed families, most useful ones first."""
    preferred = ["Arial", "Arial Black", "Arial Narrow", "Helvetica", "Verdana",
                 "Tahoma", "Trebuchet MS", "Georgia", "Impact", "Futura",
                 "Times New Roman", "Courier New", "Comic Sans MS"]
    found = {family for (family, _, _) in font_index()}
    ordered = [f for f in preferred if f in found]
    return ordered + sorted(found - set(ordered))


def resolve_font(family, bold, italic, size):
    index = font_index()
    for key in ((family, bold, italic), (family, bold, False),
                (family, False, italic), (family, False, False)):
        path = index.get(key)
        if path:
            return ImageFont.truetype(str(path), int(size))
    for fallback in ("Arial", "Helvetica"):
        path = index.get((fallback, bold, False)) or index.get((fallback, False, False))
        if path:
            return ImageFont.truetype(str(path), int(size))
    return ImageFont.load_default(int(size))


def wrap(text, max_chars):
    """Greedy word wrap. Mirrored by wrap() in web/editor.js.

    Explicit newlines are kept as hard breaks.
    """
    max_chars = max(1, int(max_chars))
    out = []
    for para in str(text).split("\n"):
        words = para.split()
        if not words:
            out.append("")
            continue
        line = words[0]
        for word in words[1:]:
            if len(line) + 1 + len(word) <= max_chars:
                line += " " + word
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


def prop(caption, style, key):
    """Per-caption override, falling back to the global style."""
    value = caption.get(key)
    return style[key] if value is None else value


def hex_rgb(value):
    value = str(value).lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def block_metrics(draw, caption, style):
    """Wrapped lines plus the box the text occupies, in video pixels."""
    size = int(prop(caption, style, "fontSize"))
    font = resolve_font(style["fontFamily"], style["bold"], style["italic"], size)
    lines = wrap(caption["text"], prop(caption, style, "maxCharsPerLine"))
    widths = [draw.textlength(line, font=font) for line in lines]
    block_w = max(widths) if widths else 0
    line_h = size * float(style["lineSpacing"])
    block_h = line_h * len(lines)

    x = float(prop(caption, style, "x"))
    y = float(prop(caption, style, "y"))
    align = prop(caption, style, "align")
    left = x - block_w / 2 if align == "center" else x - block_w if align == "right" else x

    return {"font": font, "size": size, "lines": lines, "line_h": line_h,
            "block_w": block_w, "block_h": block_h, "x": x, "y": y,
            "left": left, "align": align}
