"""Flatten editor Common Images into the *native UI bitmap*, not the background.

This module has no Qt dependencies. Native .data has one osdImg slot, so a
JSON project retains editable source images and composites them exactly once
for each export. Native Text/Bar/Arc remain separate live elements above this
bitmap. Position and size are native canvas pixels. Z order applies among
Common Images only, with original widget order breaking equal-Z ties.
"""
from __future__ import annotations

import base64
import io
from PIL import Image, ImageDraw, UnidentifiedImageError


def common_image_scene_z(z_index: int) -> float:
    """Keep every Common Image below live widgets, preserving intra-image Z."""
    return -2000.0 + int(z_index) / 1000.0


def common_image_widgets(widgets: list[dict]) -> list[dict]:
    """Return images in paint order (stable for equal z_index)."""
    return sorted((w for w in widgets if w.get('kind') in ('image', 'card', 'static_text')),
                  key=lambda w: int(w.get('z_index', 10)))


def bake_common_images(original_ui: Image.Image, widgets: list[dict]) -> Image.Image:
    """Return a new native RGBA UI image with all editor Image widgets baked.

    Source UI and JSON image records are NEVER mutated. Each export starts from
    the original UI layer, avoiding double baking when the user saves twice.
    Translucent pixels retain correct alpha; negative/out-of-bounds positions
    are clipped by Pillow rather than wrapped. No theme background is baked.
    """
    canvas = original_ui.convert('RGBA').copy()
    for widget in common_image_widgets(widgets):
        name = widget.get('name', 'Image')
        if widget.get('kind') == 'static_text':
            from native_static_text import render_static_text
            canvas.alpha_composite(render_static_text(widget), dest=(widget['x'], widget['y']))
            continue
        if widget.get('kind') == 'card':
            canvas.alpha_composite(render_card(widget), dest=(widget['x'], widget['y']))
            continue
        encoded = widget.get('image_data')
        if not encoded:
            raise ValueError(f'{name}: choose an image in Properties before exporting .data')
        try:
            raw = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(raw)) as source:
                source.load()
                image = source.convert('RGBA')
        except (ValueError, TypeError, OSError, UnidentifiedImageError) as exc:
            raise ValueError(f'{name}: invalid source image') from exc
        width, height = widget.get('width', image.width), widget.get('height', image.height)
        if type(width) is not int or type(height) is not int or width < 1 or height < 1:
            raise ValueError(f'{name}: image Width/Height must be positive integers')
        if image.size != (width, height):
            image = image.resize((width, height), resample=Image.Resampling.BILINEAR)
        x, y = widget['x'], widget['y']
        canvas.alpha_composite(image, dest=(x, y))
    return canvas


def _rgba(value: str) -> tuple[int, int, int, int]:
    """Interpret the editor's #RRGGBB and #AARRGGBB color values."""
    from theme_engine import parse_widget_color
    color = parse_widget_color(value)[1:]
    if len(color) == 6:
        return (*bytes.fromhex(color), 255)
    alpha, red, green, blue = bytes.fromhex(color)
    return (red, green, blue, alpha)


def render_card(widget: dict) -> Image.Image:
    """Rasterize a rounded Card on an isolated transparent layer (no Qt)."""
    width = widget.get('width', 120)
    height = widget.get('height', 80)
    if type(width) is not int or type(height) is not int or not 1 <= width <= 480 or not 1 <= height <= 480:
        raise ValueError(f"{widget.get('name', 'Card')}: invalid Width/Height")
    radius = max(0, min(int(widget.get('border_radius', 12)), width // 2, height // 2))
    border = max(0, min(int(widget.get('border_width', 1)), width // 2, height // 2))
    background = _rgba(widget.get('background_color', '#243447'))
    outline = _rgba(widget.get('border_color', '#6A91BD'))
    # Supersampling smooths rounded corners without requiring Qt in export.
    scale = 4
    bounds = (width * scale, height * scale)
    layer = Image.new('RGBA', bounds, (0, 0, 0, 0))
    drawing = ImageDraw.Draw(layer)
    drawing.rounded_rectangle((0, 0, bounds[0]-1, bounds[1]-1),
                              radius=radius*scale,
                              fill=outline if border and outline[3] else background)
    if border and outline[3]:
        left = border*scale
        if left*2 < bounds[0] and left*2 < bounds[1]:
            drawing.rounded_rectangle((left, left, bounds[0]-1-left, bounds[1]-1-left),
                                      radius=max(0, radius-border)*scale, fill=background)
    return layer.resize((width, height), Image.Resampling.LANCZOS)
