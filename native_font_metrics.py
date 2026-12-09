"""Calibrated short-text native font bitmap dimensions.

These anchors come from the supplied original Turing 3.5-inch stock .data
landscape/portrait theme fonts (size -> W, H):
18 -> 10,13; 24 -> 14,18; 30 -> 16,21; 40 -> 22,28.

Intermediate sizes are interpolated as an approximation. The original source
application has not been run with every intermediate size, so those should be
confirmed on hardware/native editor before claiming pixel-perfect behavior.
"""

from __future__ import annotations

FONT_ANCHORS = ((18, 10, 13), (24, 14, 18), (30, 16, 21), (40, 22, 28))
# The actual native editor exposes only these four font sizes. Interpolation
# below is retained solely for previously saved nonstandard values.
NATIVE_FONT_SIZES = tuple(size for size, _width, _height in FONT_ANCHORS)

# The original Windows editor offers only 18/24/30/40. Studio also exposes
# 14 as an optional compact native Text size. Its W/H are extrapolated from
# the stock size-18 bitmap and must be visually checked in the native app.
# Keep NATIVE_FONT_SIZES restricted to the verified original choices.
EDITOR_FONT_SIZES = (14,) + NATIVE_FONT_SIZES


def native_short_glyph_size(font_size: int) -> tuple[int, int]:
    """Return width/height for a short-string TItem, anchored to stock fonts."""
    size = int(font_size)
    if not 1 <= size <= 480:
        raise ValueError('Native short-text font size must be from 1 to 480')
    for exact, width, height in FONT_ANCHORS:
        if size == exact:
            return width, height
    if size < FONT_ANCHORS[0][0]:
        x0, w0, h0 = 0, 0, 0
        x1, w1, h1 = FONT_ANCHORS[0]
    elif size > FONT_ANCHORS[-1][0]:
        x0, w0, h0 = 0, 0, 0
        x1, w1, h1 = FONT_ANCHORS[-1]
    else:
        i = next(i for i, anchor in enumerate(FONT_ANCHORS) if anchor[0] > size)
        x0, w0, h0 = FONT_ANCHORS[i-1]
        x1, w1, h1 = FONT_ANCHORS[i]
    factor = (size-x0)/(x1-x0)
    return (max(1, round(w0+(w1-w0)*factor)),
            max(1, round(h0+(h1-h0)*factor)))
