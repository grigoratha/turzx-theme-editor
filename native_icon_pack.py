"""Tiny offline vector-icon catalog for editor-only Common Icon widgets.

Icons are selected Font Awesome Free 6.7.2 solid SVGs, redistributed with
assets/icon_pack/LICENSE-FontAwesome.txt (Icons: CC BY 4.0). No font files or
network lookup. The editor embeds *rendered PNG bytes* in normal Common Image
records so the existing Pillow-based native .data exporter is unchanged.
"""
from __future__ import annotations

import base64
import json
import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

_ROOT = Path(__file__).resolve().parent / 'assets' / 'icon_pack'


@lru_cache(maxsize=1)
def icon_catalog() -> dict[str, tuple[str, ...]]:
    """Only icons physically shipped in the source overlay are offered."""
    manifest = json.loads((_ROOT / 'manifest.json').read_text(encoding='utf-8'))
    groups = {}
    for category, values in manifest.items():
        names = tuple(name for name in values
                      if isinstance(name, str) and re.fullmatch(r'[a-z0-9-]+', name)
                      and (_ROOT / (name + '.svg')).is_file())
        if names:
            groups[str(category)] = names
    return groups


def icon_names() -> set[str]:
    return {name for items in icon_catalog().values() for name in items}


@lru_cache(maxsize=256)
def icon_png_base64(name: str, color: str, width: int, height: int) -> str:
    """Render SVG to pixel-exact, transparent PNG for both Studio and osdImg.

    This is called ONLY by the Windows Qt editor. Native export consumes the
    embedded image_data and never needs Qt or the SVG assets. Rendering at 3x
    then downsampling keeps small on-device pictograms clear.
    """
    if name not in icon_names():
        raise ValueError(f'Icon {name!r} is not available in the offline pack')
    if type(width) is not int or type(height) is not int or not (1 <= width <= 480 and 1 <= height <= 480):
        raise ValueError('Icon width and height must be 1..480 pixels')
    rgba = QColor(str(color))
    if not rgba.isValid():
        raise ValueError('Icon color must be a valid HEX color')
    fill = f'#{rgba.red():02x}{rgba.green():02x}{rgba.blue():02x}'
    raw_svg = (_ROOT / (name + '.svg')).read_text(encoding='utf-8')
    # The shipped SVGs use the default inherited fill and no external assets.
    svg = raw_svg.replace('<svg ', f'<svg fill="{fill}" ', 1).encode('utf-8')
    renderer = QSvgRenderer(QByteArray(svg))
    if not renderer.isValid():
        raise ValueError(f'Unable to render SVG icon: {name}')
    scale = 3
    high = QImage(width * scale, height * scale, QImage.Format_ARGB32_Premultiplied)
    high.fill(Qt.transparent)
    painter = QPainter(high)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setOpacity(rgba.alphaF())
        # Small, consistent optical inset; do not crop arrow heads or outlines.
        pad = max(1.0, min(width, height) * 0.05) * scale
        renderer.render(painter, QRectF(pad, pad,
                                        max(1.0, high.width() - 2*pad),
                                        max(1.0, high.height() - 2*pad)))
    finally:
        painter.end()
    result = high.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    buffer = QBuffer()
    if not buffer.open(QIODevice.WriteOnly) or not result.save(buffer, 'PNG'):
        raise ValueError('Unable to encode icon PNG')
    return base64.b64encode(bytes(buffer.data())).decode('ascii')
