"""Best-effort native theme preview geometry, independent of Qt.

This is not an authoritative reimplementation of the stock renderer.
Values are deliberately kept separate from exported native properties.
"""


def preview_text_dimensions(value, data):
    """Use serialized native glyph width, height and character advance."""
    from native_font_preview import native_text_layout
    metrics = native_text_layout(value, data)
    return metrics['width'], metrics['height']


def arc_bounds(radius, stroke=0):
    """Qt bounding rectangle includes the stroke outside the nominal diameter.

    Widget X remains the circle-left coordinate, and widget Y its center.
    """
    r = max(1, int(radius))
    half_stroke = max(0, float(stroke)) / 2
    return (-half_stroke, -r-half_stroke, 2*r+2*half_stroke, 2*r+2*half_stroke)


def arc_draw_start(data):
    """Render a fixed cached-ring segment at Start Percentage's native index.

    Native arcs store 100 ordered pixel-cache sectors. Percentage selects
    the beginning of those sectors; it does not rotate the physical cache.
    For imported files sector 0 comes from the actual cache measurements.
    In stock 3.5-inch examples the cache begins near 290 degrees clockwise
    from 3 o'clock. Editor sample fill is 12.5% (half of the previous quarter-circle preview).
    """
    percent = float(data.get('start_percentage', 0) or 0)
    zero = float(data.get('native_arc_zero_angle', 290.0))
    return -(zero + (percent % 100.0) * 3.6)


def arc_draw_span(data):
    """Preview a sample fill clockwise, independently of Start Percent.

    This is illustrative sensor data, not a persisted arc span: the device
    calculates the displayed arc fill from the live sensor value.
    """
    return -45.0


def arc_subdivision_segments(start_degrees, sweep_degrees, divisions=18, gap_degrees=2.2):
    """Split a clockwise or counter-clockwise sample sweep into segments."""
    sweep = abs(float(sweep_degrees))
    if sweep <= 0 or divisions <= 0:
        return []
    sign = -1 if sweep_degrees < 0 else 1
    size = sweep / divisions
    gap = min(max(0.0, float(gap_degrees)), size * 0.6)
    visible = size - gap
    return [(float(start_degrees) + sign * (index * size + gap * 0.5), sign * visible)
            for index in range(divisions)]
