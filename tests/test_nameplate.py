"""The name lettered on a bordered portrait's plate (BORDERS_AND_TASKS_PLAN.md S-2).

    .venv/bin/python -m pytest -q tests/test_nameplate.py
"""
from __future__ import annotations

import io

import pytest
from PIL import Image, ImageChops

from services import nameplate as npl
from services import portrait_templates as pt


def _png(colour, size=(896, 1152)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "PNG")
    return buf.getvalue()


def _open(png):
    return Image.open(io.BytesIO(png)).convert("RGB")


@pytest.mark.parametrize("lettering", pt.LETTERINGS)
def test_only_the_foot_changes_and_the_size_is_kept(lettering):
    raw = _png((60, 40, 30))
    out = _open(npl.letter(raw, "Corwin of Amber", lettering))
    assert out.size == (896, 1152)
    box = ImageChops.difference(out, _open(raw)).getbbox()
    assert box is not None and box[1] >= 1152 - round(1152 * npl.BAND)


def test_every_lettering_has_its_font_and_licence():
    for f in npl.FONTS.values():
        assert (npl.FONT_DIR / f).is_file()
    assert sorted(npl.FONTS) == sorted(pt.LETTERINGS)
    assert len(list(npl.FONT_DIR.glob("*OFL.txt"))) == 4 and (npl.FONT_DIR / "DejaVu-LICENSE.txt").is_file()


def test_a_long_name_goes_onto_two_lines_and_fits():
    from PIL import ImageDraw
    name = "Oberon Bartholomew Fitzwilliam Montgomery-Ashcombe of Rebma"[:60]
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    lines, font = npl._fit(draw, name, "roman", round(896 * npl.PLATE_W) - 40, round(1152 * npl.BAND * npl.PLATE_H))
    assert len(lines) == 2 and " ".join(lines) == name and font.size >= npl.MIN_PX
    assert max(npl._width(draw, x, font) for x in lines) <= round(896 * npl.PLATE_W) - 40


def test_a_name_beyond_latin_uses_the_wide_face():
    assert npl.face_for("Корвин", "blackletter") == "plain"
    assert npl.face_for("Æthelríc Ōtomo", "script") == "script"           # Ō is Latin Extended-A: kept
    assert npl.face_for("Æthelríc", "script") == "script"
    npl.letter(_png((10, 10, 10)), "Корвин", "blackletter")


def test_dark_and_light_pictures_get_contrasting_plates():
    for colour, want_light_text in (((20, 20, 30), True), ((230, 225, 210), False)):
        out = _open(npl.letter(_png(colour), "Fiona", "roman"))
        foot = out.crop((0, 1152 - round(1152 * npl.BAND), 896, 1152))
        lightest = max(sum(px) for px in foot.getdata())
        darkest = min(sum(px) for px in foot.getdata())
        if want_light_text:
            assert lightest > 600, lightest          # ivory letters on a dark plate
        else:
            assert darkest < 200, darkest            # dark letters on a light plate


def test_no_name_is_no_change():
    raw = _png((1, 2, 3))
    assert npl.letter(raw, "  ", "roman") == raw
