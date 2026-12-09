"""Deterministic 25-percentage-point canvas zoom stops."""

import math

ZOOM_STEP = 0.25
MIN_ZOOM = 0.25
MAX_ZOOM = 4.0


def stepped_zoom(current: float, direction: int) -> float:
    """Step to the next grid stop in the given direction, including 100%.

    Also handles an arbitrary Fit / trackpad scale: 120% -> 100% zoom out,
    or 120% -> 125% zoom in. No cumulative floating-point drift.
    """
    if not math.isfinite(current) or current <= 0:
        raise ValueError('Zoom scale must be finite and positive')
    if direction == 0:
        return current
    tolerance = 1e-8
    if direction > 0:
        step_index = math.floor((current + tolerance) / ZOOM_STEP) + 1
    else:
        step_index = math.ceil((current - tolerance) / ZOOM_STEP) - 1
    return round(max(MIN_ZOOM, min(MAX_ZOOM, step_index * ZOOM_STEP)), 4)
