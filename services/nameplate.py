"""The character's name lettered on a plate at the foot of a bordered portrait (BORDERS_AND_TASKS_PLAN.md D-3, D-4).

The image model draws the frame and leaves a plain band at the bottom (portrait_prompt); this puts a plate in
that band, coloured from the picture, and letters the exact name on it. Code, not the model, so the name is
always spelled right. Only the bottom BAND of the picture changes; its size never does.
"""
from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageStat

FONT_DIR = Path(__file__).with_name("fonts")
FONTS = {"roman": "Cinzel.ttf", "oldbook": "IMFellEnglish.ttf", "blackletter": "UnifrakturMaguntia.ttf",
         "script": "GreatVibes.ttf", "plain": "DejaVuSerif.ttf"}
WIDE = "plain"                  # the face with the most scripts: a name with letters beyond Latin uses it
LATIN_END = 0x24F               # Basic Latin to Latin Extended-B
BAND = 0.11                     # of the picture's height, at its foot
PLATE_W = 0.70                  # the plate's widest, of the picture's width
PLATE_H = 0.72                  # of the band
MIN_PX = 16
COVER = 0.85
IVORY, INK = (240, 232, 210), (28, 24, 20)


@lru_cache(maxsize=64)
def _font(lettering: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / FONTS[lettering]), size)


def face_for(name: str, lettering: str) -> str:
    """The lettering to use: the chosen one, unless the name has letters it may lack (D-3)."""
    if lettering not in FONTS:
        lettering = "roman"
    return WIDE if any(ord(c) > LATIN_END for c in name) else lettering


def _width(draw: ImageDraw.ImageDraw, text: str, font) -> int:
    l, _, r, _ = draw.textbbox((0, 0), text, font=font)
    return r - l


def _largest(draw, lines, lettering: str, max_w: int, start: int, floor: int) -> int:
    size = max(floor, start)
    while size > floor and max(_width(draw, x, _font(lettering, size)) for x in lines) > max_w:
        size -= 1
    return size


def _fit(draw, name: str, lettering: str, max_w: int, max_h: int):
    """(lines, font): the name on one line, or on two when that letters it larger, as large as fits, down to
    MIN_PX (less only on a picture too small for it); cut with … as a last resort."""
    floor = min(MIN_PX, max(6, int(max_h * 0.62)))
    one = _largest(draw, [name], lettering, max_w, int(max_h * 0.62), floor)
    words = name.split()
    if len(words) > 1:
        mid = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(name) / 2))
        lines = [" ".join(words[:mid]), " ".join(words[mid:])]
        two = _largest(draw, lines, lettering, max_w, int(max_h * 0.40), floor)
        fits_one = _width(draw, name, _font(lettering, one)) <= max_w
        if two > one or not fits_one:
            font = _font(lettering, two)
            if max(_width(draw, x, font) for x in lines) <= max_w:
                return lines, font
    font = _font(lettering, one)
    if _width(draw, name, font) <= max_w:
        return [name], font
    text = name
    while len(text) > 1 and _width(draw, text + "…", font) > max_w:
        text = text[:-1]
    return [text.rstrip() + "…"], font


def letter(png: bytes, name: str, lettering: str = "roman") -> bytes:
    """`png` with `name` on a plate at its foot, as a PNG of the same size. No name: the picture unchanged."""
    name = " ".join(str(name or "").split())
    if not name:
        return png
    with Image.open(io.BytesIO(png)) as src:
        im = src.convert("RGBA")
    w, h = im.size
    band = max(1, round(h * BAND))
    top = h - band
    face = face_for(name, lettering)

    r, g, b = ImageStat.Stat(im.crop((0, top, w, h)).convert("RGB")).mean[:3]
    dark = 0.299 * r + 0.587 * g + 0.114 * b < 140
    if dark:                     # a dark foot: a darker plate, ivory letters
        fill, rule, ink = (int(r * 0.35), int(g * 0.35), int(b * 0.35)), (200, 180, 130), IVORY
    else:                        # a light foot: a lighter plate, dark letters
        fill = tuple(int(c + (255 - c) * 0.55) for c in (r, g, b))
        rule, ink = (90, 70, 40), INK

    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    plate_h = max(min(band, MIN_PX + 8), round(band * PLATE_H))      # inside the band, even on a tiny picture
    pad = max(2, plate_h // 3)
    lines, font = _fit(draw, name, face, round(w * PLATE_W) - 2 * pad, plate_h)
    text_w = max(_width(draw, x, font) for x in lines)
    plate_w = min(round(w * PLATE_W), max(round(w * 0.35), text_w + 2 * pad))
    x0, y0 = (w - plate_w) // 2, top + (band - plate_h) // 2
    box = (x0, y0, x0 + plate_w, y0 + plate_h)
    radius = plate_h // 5
    draw.rounded_rectangle(box, radius=radius, fill=(*fill, round(255 * COVER)))
    inset = max(2, plate_h // 12)
    draw.rounded_rectangle((box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset),
                           radius=max(1, radius - inset), outline=(*rule, 220), width=max(1, plate_h // 40))
    line_h = plate_h / (len(lines) + 1)
    for i, text in enumerate(lines, 1):
        draw.text((w / 2, y0 + line_h * i), text, font=font, fill=(*ink, 255), anchor="mm")

    out = Image.alpha_composite(im, overlay)
    buf = io.BytesIO()
    out.convert("RGB" if src.mode in ("RGB", "P", "L") else "RGBA").save(buf, "PNG")
    return buf.getvalue()
