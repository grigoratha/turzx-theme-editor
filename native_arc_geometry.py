"""Native arc pixel-cache handling for Turing 3.5-inch theme exports.

The stock .NET theme stores a *precomputed* archData (XY pixel pairs), and
100 per-percent segment lengths in dataLenArray. Merely changing archR and
archWidth in the binary leaves the OLD geometry on the device. Generated
arc caches here are resampled from the stock application's own pixel data;
no font, color, or other theme fields are affected.
"""

from __future__ import annotations

import math


def preview_radius(native_radius):
    """The serialized archR is an arc *diameter*, not a circle radius."""
    return max(1, round(float(native_radius) / 2))


PREVIEW_RADIUS_RATIO = 0.5


def native_arc_anchor_offset(diameter, stroke):
    """Stock renderer's arc raster origin relative to the preview's anchor.

    Crosshair tests with a 52/8 arc established that native Y=130 gives a
    visible center at Y=160 (a +30px delta). The stock pixel cache spans
    diameter + stroke pixels; its upper-left origin explains that offset.
    X uses the editor's circle-left coordinate, not its outer stroke-left.
    An 8px stroke therefore adds 4px to the native X origin.

    This is a geometry-derived calibration; other sizes still warrant a
    physical-device comparison.
    """
    return round(float(stroke) / 2), round((float(diameter) + float(stroke)) / 2)


def editor_to_native_arc_position(x, y, radius, stroke):
    """Convert editor (circle left X, center Y) to native cached-pixel origin."""
    dx, dy = native_arc_anchor_offset(radius, stroke)
    return int(x) - dx, int(y) - dy


def native_to_editor_arc_position(x, y, radius, stroke):
    """Inverse mapping, required for lossless stock-theme import/export."""
    dx, dy = native_arc_anchor_offset(radius, stroke)
    return int(x) + dx, int(y) + dy


def cache_offset(stroke):
    """The native files use offset 23 at width 14, 28 at 5, 29 at 2."""
    return max(0, round(30 - float(stroke) / 2))


def resample_arc_cache(pixel_data, section_lengths, source_diameter, source_width,
                       target_diameter, target_width):
    """Scale native XY pixels, preserving the original application's ordering.

    Each of the 100 dataLenArray entries counts BYTE lengths (X,Y pairs), not
    item counts. Duplicate scaled pixels within a one-percent segment are
    removed. This reproduces the original percent segmentation while using
    the requested diameter/width; it does not assert pixel-perfect GDI output.
    """
    old_data = bytes(pixel_data)
    sections = list(section_lengths)
    if len(sections) != 100 or any(v < 0 or v % 2 for v in sections):
        raise ValueError('Native arc cache requires 100 even-byte section lengths')
    if sum(sections) != len(old_data):
        raise ValueError('Native arc cache segment lengths disagree with pixels')
    if source_diameter < 1 or source_width < 1 or target_diameter < 1 or target_width < 1:
        raise ValueError('Invalid native arc dimensions')
    old_outer = float(source_diameter) + float(source_width)
    new_outer = float(target_diameter) + float(target_width)
    scale = new_outer / old_outer
    # Cache source coordinates span 0..(diameter + stroke - 1). Resample
    # using the outer extent, and preserve the original per-percent order.
    new_data = bytearray()
    new_lengths = []
    p = 0
    for n in sections:
        seen = set()
        chunk = bytearray()
        for i in range(p, p + n, 2):
            x = max(0, min(255, round(old_data[i] * scale)))
            y = max(0, min(255, round(old_data[i + 1] * scale)))
            point = (x, y)
            if point not in seen:
                seen.add(point)
                chunk.extend(point)
        p += n
        new_lengths.append(len(chunk))
        new_data.extend(chunk)
    return bytes(new_data), bytes(new_lengths)


def cached_arc_start_angle(pixel_data, section_lengths, diameter, stroke):
    """Estimate the angular start of the actual 100-section stock pixel cache.

    The native renderer consumes the cached XY points, not just startPer.  In
    older Studio exports the scalar field could change without updating them.
    Compare each segment's centroid to the expected offset within its 3.6
    degree sector to infer the source origin, even for an inconsistent field.

    Returns a clockwise angle in degrees from the middle-right (3 o'clock).
    """
    pixels = bytes(pixel_data)
    sections = bytes(section_lengths)
    if len(sections) != 100 or sum(sections) != len(pixels) or any(n % 2 for n in sections):
        raise ValueError('Invalid native arc pixel cache')
    center = (float(diameter) + float(stroke)) / 2.0
    offset = 0
    vx = vy = 0.0
    used = 0
    for index, n in enumerate(sections):
        if index >= 18:
            break
        if n:
            points = [(pixels[j], pixels[j+1]) for j in range(offset, offset+n, 2)]
            x = sum(pt[0] for pt in points) / len(points) - center
            y = sum(pt[1] for pt in points) / len(points) - center
            if x*x + y*y > 4:
                observed = math.atan2(y, x)
                expected = math.radians((index + 0.5) * 3.6)
                vx += math.cos(observed - expected)
                vy += math.sin(observed - expected)
                used += 1
        offset += n
    if not used:
        raise ValueError('Native arc cache has no usable start segments')
    return math.degrees(math.atan2(vy, vx)) % 360.0
