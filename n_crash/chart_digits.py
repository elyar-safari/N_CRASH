"""Recognize a single large multiplier from the shapes of its displayed glyphs."""

import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

FONT_FILES = ("arialbd.ttf", "segoeuib.ttf", "verdanab.ttf", "tahomabd.ttf", "calibrib.ttf")
GLYPH_SIZE = (22, 30)
DIGITS = "0123456789"


def mask_for(image):
    return image.convert("L").point([0] * 165 + [255] * 91)


def signature(glyph):
    return glyph.resize(GLYPH_SIZE, Image.Resampling.LANCZOS), glyph.width / glyph.height


@lru_cache(maxsize=1)
def templates():
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    models = []
    for filename in FONT_FILES:
        try:
            font = ImageFont.truetype(str(fonts / filename), 85)
        except OSError:
            continue
        shapes = {}
        for char in DIGITS + "xX":
            a, b, c, d = font.getbbox(char)
            picture = Image.new("L", (c - a, d - b))
            ImageDraw.Draw(picture).text((-a, -b), char, font=font, fill=255)
            mask = mask_for(picture)
            shapes[char] = signature(mask.crop(mask.getbbox()))
        models.append(shapes)
    return models


def groups(mask):
    """Return glyphs in left-to-right order, ignoring isolated bright pixels."""
    columns = mask.resize((mask.width, 1), Image.Resampling.BOX).tobytes() + b"\0"
    start = None
    for x, count in enumerate(columns):
        if count >= 3 and start is None:
            start = x
        elif count < 3 and start is not None:
            if x - start >= 2:
                band = mask.crop((start, 0, x, mask.height))
                _, top, _, bottom = band.getbbox()
                yield band.crop((0, top, band.width, bottom)), bottom
            start = None


def distance(observed, prototype):
    sample, aspect = observed
    known, model_aspect = prototype
    return (ImageStat.Stat(ImageChops.difference(sample, known)).mean[0] / 255
            + 0.25 * abs(aspect - model_aspect))


def recognize_digits(png):
    with Image.open(BytesIO(png)) as bitmap:
        glyphs = list(groups(mask_for(bitmap)))
    if not 5 <= len(glyphs) <= 10:
        return None
    # The trailing four glyphs are decimal point, two decimals, and x.
    point = len(glyphs) - 4
    numbers = glyphs[:point] + glyphs[point + 1:-1]
    heights = [glyph.height for glyph, _ in numbers]
    line = max(heights)
    baseline = max(bottom for _, bottom in numbers)
    dot, dot_bottom = glyphs[point]
    if (line < 20 or min(heights) < line * 0.77 or dot.height > line * 0.31
            or abs(dot_bottom - baseline) > line * 0.20):
        return None
    if any(abs(bottom - baseline) > line * 0.20 for _, bottom in numbers):
        return None

    suffix = signature(glyphs[-1][0])
    models = templates()
    if not models or min(distance(suffix, model[char]) for model in models for char in "xX") > 0.27:
        return None

    digits = []
    for glyph, _ in numbers:
        sample = signature(glyph)
        scores = sorted((min(distance(sample, model[char]) for model in models), char)
                        for char in DIGITS)
        score, char = scores[0]
        if score > 0.23 or scores[1][0] - score < 0.035:
            return None
        digits.append(char)
    value = int("".join(digits))
    return value if value >= 100 else None
