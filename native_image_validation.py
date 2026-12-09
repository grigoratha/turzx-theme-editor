"""Strict dimensions for user-replaced 3.5-inch native canvas image layers.

The native source may contain legacy orientation-specific bitmap resources.
Preserve unchanged originals; reject newly selected replacements with the
wrong pixel dimensions. No auto-resizing, cropping, or stretching is performed.
"""
from __future__ import annotations
import base64
import io
from pathlib import Path
from PIL import Image, UnidentifiedImageError


def expected_canvas_dimensions(orientation: str) -> tuple[int, int]:
    if orientation == 'landscape':
        return (480, 320)
    if orientation == 'portrait':
        return (320, 480)
    raise ValueError(f'Unsupported orientation: {orientation!r}')


def _require_size(actual: tuple[int, int], orientation: str, role: str) -> None:
    expected = expected_canvas_dimensions(orientation)
    if actual != expected:
        w, h = expected
        aw, ah = actual
        raise ValueError(
            f'{role} must be exactly {w} x {h} pixels for a {orientation} theme. '
            f'The selected image is {aw} x {ah} pixels. '
            'The image was not changed; resize it externally and try again.'
        )


def encode_exact_canvas_png(path: str | Path, orientation: str, role: str) -> str:
    """Validate file dimensions *before* converting to lossless RGBA PNG."""
    with Image.open(path) as image:
        _require_size(image.size, orientation, role)
        converted = image.convert('RGBA')
    with io.BytesIO() as output:
        converted.save(output, format='PNG', optimize=True)
        return base64.b64encode(output.getvalue()).decode('ascii')


def decode_exact_canvas_image(value: str, orientation: str, role: str) -> Image.Image:
    """Validate programmatic/JSON edits too: never let the writer resize them."""
    if not isinstance(value, str):
        raise ValueError(f'{role}: expected a base64-encoded image')
    try:
        raw = base64.b64decode(value, validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            _require_size(image.size, orientation, role)
            return image.convert('RGBA')
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError(f'{role}: invalid image data') from exc
