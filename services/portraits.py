"""Portraits (N1_PLAN.md S-6): a PNG, JPEG or WebP of at most 8 MiB, kept as it came apart from
what isn't needed to draw it.

`portrait(raw)` is the one door: the Studio's upload and an imported card's picture both go
through it. It answers `(bytes, type)` or raises `PortraitError` with a message for the GM.
Cleaning keeps the picture's own encoding (no re-compression; only a photo whose EXIF says to
rotate it is redrawn upright first) and drops text, EXIF, XMP,
comments, content credentials and anything after the image: a PNG card's embedded card data
goes too, so a stored portrait never carries a second, stale copy of the card. The PNG and
JPEG cleaners come from Whimsy (`services/adventure_io.py`, `clean_image`).
"""
from __future__ import annotations

import io
from typing import Optional

MAX_BYTES = 8 * 1024 * 1024

_PNG = b"\x89PNG\r\n\x1a\n"
# What a PNG needs to look right, animation included. Anything else could be metadata.
_PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT",
             b"bKGD", b"pHYs", b"acTL", b"fcTL", b"fdAT"}
_JPEG_APPS = {0xE0: b"JFIF\0", 0xE2: b"ICC_PROFILE\0", 0xEE: b"Adobe"}    # these change how it looks
# WebP: the image, its alpha, animation and colour profile. EXIF and XMP go.
_WEBP_KEEP = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}
_VP8X_EXIF, _VP8X_XMP = 0x08, 0x04


class PortraitError(ValueError):
    pass


def kind_of(raw: bytes) -> Optional[str]:
    if raw.startswith(_PNG):
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def portrait(raw: bytes) -> tuple[bytes, str]:
    """The picture to store, cleaned, with its type; `PortraitError` says why not."""
    if len(raw) > MAX_BYTES:
        raise PortraitError(f"that picture is {len(raw) / 1048576:.1f} MiB; a portrait can be at most 8 MiB")
    kind = kind_of(raw)
    if kind is None:
        raise PortraitError("that isn't a PNG, JPEG or WebP picture")
    raw = _upright(raw, kind)
    clean = {"image/png": _clean_png, "image/jpeg": _clean_jpeg, "image/webp": _clean_webp}[kind](raw)
    if clean is None or not _draws(clean):
        raise PortraitError(f"that {kind.split('/')[1].upper()} picture is damaged and can't be read")
    return clean, kind


def _upright(raw: bytes, kind: str) -> bytes:
    """A photo whose EXIF says "rotate me" is redrawn upright, since cleaning drops that EXIF.
    Only then is it re-encoded (at high quality); anything else is kept byte for byte."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.getexif().get(0x0112, 1) in (None, 1) or getattr(im, "is_animated", False):
                return raw
            icc = im.info.get("icc_profile")
            fixed = ImageOps.exif_transpose(im)
            out = io.BytesIO()
            fmt = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[kind]
            extra = {"quality": 95} if fmt != "PNG" else {}
            if fmt == "JPEG" and fixed.mode not in ("RGB", "L", "CMYK"):
                fixed = fixed.convert("RGB")
            fixed.save(out, fmt, **extra, **({"icc_profile": icc} if icc else {}))
            return out.getvalue()
    except Exception:  # noqa: BLE001 - unreadable here: the checks after this say so
        return raw


def _draws(raw: bytes) -> bool:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
        return True
    except Exception:  # noqa: BLE001 - any decoder failure is "can't be read"
        return False


def _clean_png(raw: bytes) -> Optional[bytes]:
    out, at = [_PNG], len(_PNG)
    while at + 12 <= len(raw):
        size = int.from_bytes(raw[at:at + 4], "big")
        kind, end = raw[at + 4:at + 8], at + 12 + size
        if end > len(raw):
            return None
        if kind in _PNG_KEEP:
            out.append(raw[at:end])
        at = end
        if kind == b"IEND":
            return b"".join(out)                # anything after the image goes too
    return None


def _clean_jpeg(raw: bytes) -> Optional[bytes]:
    out, at = [raw[:2]], 2
    while at + 4 <= len(raw) or raw[at:at + 2] == b"\xff\xd9":
        if raw[at] != 0xFF:
            return None
        marker = raw[at + 1]
        if marker == 0xFF:                      # padding before a marker
            at += 1
            continue
        if marker == 0xD9:                      # the end: anything after it goes
            return b"".join(out) + b"\xff\xd9"
        end = at + 2 + int.from_bytes(raw[at + 2:at + 4], "big")
        if end < at + 4 or end > len(raw):
            return None
        segment = raw[at:end]
        at = end
        if marker == 0xDA:                      # a scan: its data runs to the next real marker
            while at + 1 < len(raw) and not (raw[at] == 0xFF and raw[at + 1] not in (0x00, 0xFF)
                                             and not 0xD0 <= raw[at + 1] <= 0xD7):
                at += 1
            out.append(segment + raw[end:at])
        elif 0xE0 <= marker <= 0xEF:
            if marker in _JPEG_APPS and segment[4:].startswith(_JPEG_APPS[marker]):
                out.append(segment)
        elif marker != 0xFE:
            out.append(segment)
    return None


def _clean_webp(raw: bytes) -> Optional[bytes]:
    """RIFF chunks: a fourcc, a little-endian size, the data padded to an even length."""
    end = min(len(raw), 8 + int.from_bytes(raw[4:8], "little"))
    out, at = [], 12
    while at + 8 <= end:
        kind, size = raw[at:at + 4], int.from_bytes(raw[at + 4:at + 8], "little")
        stop = at + 8 + size + (size & 1)
        if at + 8 + size > end:
            return None
        if kind in _WEBP_KEEP:
            chunk = bytearray(raw[at:min(stop, end)])
            if kind == b"VP8X" and size >= 1:
                chunk[8] &= ~(_VP8X_EXIF | _VP8X_XMP) & 0xFF   # it no longer says EXIF or XMP follow
            out.append(bytes(chunk))
        at = stop
    if not out:
        return None
    body = b"WEBP" + b"".join(out)
    return b"RIFF" + len(body).to_bytes(4, "little") + body
