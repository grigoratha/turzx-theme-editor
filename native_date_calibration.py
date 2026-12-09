"""Date preview glyph-spacing calibration.

No Date-specific X/Y offsets are used. Date and Time with the same stored
Y coordinate share the same visual vertical origin. Native file coordinates
are never modified by this preview-only helper.
"""


def preview_date_adjustment(name: str, data: dict) -> tuple[float, float, float]:
    """Return (visual_x, visual_y, character_advance_multiplier)."""
    if name != 'Date':
        return (0.0, 0.0, 1.0)
    if (int(data.get('font_size', 18)) == 18
            and int(data.get('font_spacing', 11)) == 11
            and int(data.get('native_glyph_width', 10)) == 10
            and int(data.get('native_glyph_height', 13)) == 13):
        return (0.0, 0.0, 10.0 / 11.0)
    return (0.0, 0.0, 1.0)
