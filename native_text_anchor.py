"""Measured native text ink origins used by the Theme Studio preview.

The 480 x 320 reference calibration established these offsets for original
font size 18 / spacing 11:
    isLongStr=False  -> first ink at stored (X+0, Y+2)
    isLongStr=True   -> first ink at stored (X+4, Y+5)

InternetUp / InternetDown are independently confirmed to begin at their
stored XY regardless of font spacing, and their short values are right-
aligned in a 00.0-width field (that horizontal inset is handled in studio.py).

Font *spacing* controls horizontal character advance, not glyph size or top
bearing. In earlier versions the short-text +2px calibration was triggered
by spacing==11, so editing spacing caused an unintended 2px vertical jump.
Apply the calibration consistently for short, compact 14..18 text while
retaining the known network exception and the legacy long-text fallback.

Preview-only: never modify native .data coordinates or source image bytes.
"""
from __future__ import annotations

from native_gdi_text import native_text_is_long


def native_text_ink_offset(name: str, data: dict) -> tuple[float, float]:
    """Return preview ink origin without letting character spacing shift Y."""
    if name in ('InternetUp', 'InternetDown'):
        return (0.0, 0.0)
    size = int(data.get('font_size', 18))
    if not native_text_is_long(name, data):
        # Original 18px short text has a 2px top bearing. Preserve that
        # calibration for compact editor sizes, independently of spacing.
        return (0.0, 2.0) if 14 <= size <= 18 else (0.0, 0.0)
    # GDI+ native long strings carry their own bearing. This is only the
    # established spacing-independent fallback when GDI+ is unavailable.
    if size == 18:
        return (4.0, 5.0)
    return (0.0, 0.0)
