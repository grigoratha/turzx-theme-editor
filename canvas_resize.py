"""Canvas resize math shared by all editable widget visualizations.

This module deliberately has no Qt dependency: a corner drag changes only
native-backed geometry values, without scaling the rendered item bitmap or
modifying the native .data serializer.
"""

from __future__ import annotations

from native_font_metrics import EDITOR_FONT_SIZES


def _limit(number: float, lower: int, upper: int) -> int:
    return max(lower, min(upper, int(round(number))))


def resized_properties(kind: str, original: dict, delta_x: float, delta_y: float,
                       initial_bounds: tuple[float, float]) -> dict[str, int]:
    """Return updated, native-safe properties from a bottom-right grip drag.

    - Bars: independent native width/height, capped at stock bar limits.
    - Images: editor-only image width/height, same ranges as the inspector.
    - Arcs: a single diameter (native archR); never an ellipse.
    - Text: an intrinsic shape; resizing adjusts the native font size rather
      than applying an unsaved/non-native pixel stretch.

    The resize anchor stays at the widget's current position. Native arcs have
    a center-Y anchor, so increasing diameter expands vertically both ways.
    """
    if kind == 'bar':
        return {
            'width': _limit(original.get('width', 150) + delta_x, 1, 320),
            'height': _limit(original.get('height', 13) + delta_y, 1, 128),
        }
    if kind in ('image', 'card'):
        return {
            'width': _limit(original.get('width', 120) + delta_x, 1, 480),
            'height': _limit(original.get('height', 80) + delta_y, 1, 480),
        }
    if kind == 'arc':
        # Dragging the corner of a circle changes only its native diameter.
        # Pick the dominant drag direction so an inward drag shrinks it.
        change = delta_x if abs(delta_x) >= abs(delta_y) else delta_y
        return {'radius': _limit(original.get('radius', 85) + change, 1, 480)}
    if kind in ('text', 'custom', 'static_text'):
        width, height = (max(1.0, float(v)) for v in initial_bounds)
        horizontal = float(delta_x) / width
        vertical = float(delta_y) / height
        fraction = horizontal if abs(horizontal) >= abs(vertical) else vertical
        font_size = _limit(original.get('font_size', 18) * max(0.0, 1 + fraction), 8, 80)
        if kind in ('text', 'custom'):
            # Grip resizing snaps to Studio's explicit native-size options,
            # including compact 14; untouched legacy values remain unchanged.
            if abs(delta_x) < .5 and abs(delta_y) < .5:
                return {'font_size': int(original.get('font_size', 18))}
            font_size = min(EDITOR_FONT_SIZES, key=lambda size: (abs(size - font_size), size))
        return {'font_size': font_size}
    return {}
