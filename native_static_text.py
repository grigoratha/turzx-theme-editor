"""Deterministic editor Static Text bitmap renderer for native UI image composition.

Static Text is a JSON-only component. It does NOT consume the finite native
userDefine slots. Use exactly this Pillow renderer in Qt preview and on .data
export so bitmap pixels and text geometry always agree.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math
import os


@lru_cache(maxsize=32)
def _font(size: int):
    # Native fonts are not redistributed. Use an installed Windows font so the
    # editable preview and exported pixels are reproduced by the same renderer.
    candidates = (
        Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'segoeuib.ttf',
        Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'segoeui.ttf',
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    )
    for font_path in candidates:
        if font_path.is_file():
            try:
                return ImageFont.truetype(str(font_path), size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def static_text_rgba(color: str) -> tuple[int, int, int, int]:
    from theme_engine import parse_widget_color
    color = parse_widget_color(color)[1:]
    if len(color) == 6:
        return (*bytes.fromhex(color), 255)
    alpha, red, green, blue = bytes.fromhex(color)
    return (red, green, blue, alpha)


def render_static_text(widget: dict) -> Image.Image:
    """Return tight RGBA pixels at widget-local (0,0), no in-place changes."""
    value = widget.get('text', 'Static Text')
    if not isinstance(value, str):
        raise ValueError('Static Text content must be a string')
    if not value:
        return Image.new('RGBA', (1, 1), (0, 0, 0, 0))
    size = int(widget.get('font_size', 18))
    spacing = int(widget.get('font_spacing', 0))
    if not (1 <= size <= 480 and 0 <= spacing <= 200):
        raise ValueError('Static Text font size/spacing out of range')
    font = _font(size)
    lines = value.split('\n')
    advances = []
    for line in lines:
        if spacing:
            advance = sum(font.getlength(char) for char in line) + max(0, len(line) - 1) * spacing
        else:
            advance = font.getlength(line)
        advances.append(advance)
    width = max(1, int(math.ceil(max(advances, default=0) + size * .5 + 6)))
    ascent, descent = font.getmetrics()
    line_height = max(1, ascent + descent + max(3, size // 6))
    height = max(1, int(math.ceil(len(lines) * line_height + 6)))
    if width > 8192 or height > 8192:
        raise ValueError('Static Text exceeds safe render dimensions (8192 pixels)')
    image = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    ink = static_text_rgba(widget.get('color', '#FFFFFF'))
    for index, line in enumerate(lines):
        y = index * line_height
        if spacing:
            x = 0.0
            for char in line:
                draw.text((int(round(x)), y), char, font=font, fill=ink, anchor='la')
                x += font.getlength(char) + spacing
        elif line:
            draw.text((0, y), line, font=font, fill=ink, anchor='la')
    crop = image.getbbox()
    return image.crop(crop) if crop else Image.new('RGBA', (1, 1), (0, 0, 0, 0))
