"""Discover the original stock application's bar gradient resources.

The native .data theme does not bundle these BMP files.  They are application
resources that live beside config/AppConfig.data, under config/statusbar.
"""
from __future__ import annotations

from pathlib import Path

STOCK_GRADIENT_NAMES = (
    'gradient blue.bmp',
    'gradient green.bmp',
    'gradient light green.bmp',
    'gradient orange.bmp',
    'gradient purple.bmp',
    'gradient white.bmp',
)


def stock_statusbar_directory(config_path=None, candidates=None):
    """Return existing stock statusbar folder, or None.

    ``config_path`` may point to AppConfig.data, config/, or statusbar/.
    Caller-supplied ``candidates`` is useful for tests and nonstandard installs.
    """
    roots = []
    if config_path:
        p = Path(config_path)
        roots.append(p.parent if p.suffix.lower() == '.data' else p)
    if candidates is None:
        candidates = [
            Path(r'C:\Program Files\Turing Smart Screen\config'),
            Path(r'C:\Program Files (x86)\Turing Smart Screen\config'),
        ]
    roots.extend(Path(c) for c in candidates)
    for root in roots:
        folder = root if root.name.lower() == 'statusbar' else root / 'statusbar'
        if folder.is_dir():
            return folder
    return None


def stock_gradient_files(config_path=None, candidates=None):
    """Return {friendly name: absolute file path} in stock menu order."""
    folder = stock_statusbar_directory(config_path, candidates)
    if folder is None:
        return {}
    existing = {p.name.lower(): p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.bmp'}
    return {
        name.removeprefix('gradient ').removesuffix('.bmp').title(): str(existing[name])
        for name in STOCK_GRADIENT_NAMES if name in existing
    }


def gradient_bitmap_info(path):
    """Inspect dimensions and color mode; stock ramps are 1x13 24-bit BMPs."""
    from PIL import Image
    with Image.open(path) as image:
        if image.format != 'BMP':
            raise ValueError('Gradient must be a BMP image')
        return image.size, image.mode
