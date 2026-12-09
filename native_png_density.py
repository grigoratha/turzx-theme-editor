"""Copy native bitmap resolution metadata without converting pixels or coordinates.

Stock Turing .data bitmaps contain pHYs PNG chunks. Re-encoding a UI image to
bake Common Images or Cards loses that chunk unless it is explicitly carried
forward. Preserve the exact raw chunk, including unusual per-axis densities.
For previously generated images lacking density, callers may supply a trusted
stock source for the *same* bitmap slot and orientation as a fallback.
"""
from __future__ import annotations

import io
import struct
import zlib
from PIL import Image

_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def physical_density_chunk(image_bytes: bytes) -> bytes | None:
    """Return the unmodified nine-byte PNG pHYs payload, if present."""
    if not image_bytes.startswith(_SIGNATURE):
        return None
    offset = len(_SIGNATURE)
    while offset + 12 <= len(image_bytes):
        size = int.from_bytes(image_bytes[offset:offset+4], 'big')
        end = offset + size + 12
        if end > len(image_bytes):
            raise ValueError('Malformed native PNG chunk length')
        tag = image_bytes[offset+4:offset+8]
        if tag == b'pHYs':
            if size != 9:
                raise ValueError('Malformed native PNG pHYs chunk')
            return bytes(image_bytes[offset+8:offset+17])
        if tag in (b'IDAT', b'IEND'):
            break
        offset = end
    return None


def physical_density_from_image(image_bytes: bytes) -> bytes | None:
    """Read PNG pHYs exactly, or convert an original JPEG DPI to PNG density."""
    original = physical_density_chunk(image_bytes)
    if original is not None:
        return original
    with Image.open(io.BytesIO(image_bytes)) as image:
        dpi = image.info.get('dpi')
    if not (isinstance(dpi, (list, tuple)) and len(dpi) == 2
            and all(isinstance(v, (int, float)) and 0 < v < 10000 for v in dpi)):
        return None
    # PNG stores pixels per meter as unsigned integers (one inch = 0.0254 m).
    return struct.pack('>IIB', round(dpi[0]/0.0254), round(dpi[1]/0.0254), 1)


def append_physical_density(png_data: bytes, density: bytes | None) -> bytes:
    """Put a verified pHYs chunk immediately after IHDR, before PNG pixel data."""
    if density is None:
        return png_data
    if len(density) != 9:
        raise ValueError('PNG physical density must be exactly nine bytes')
    if not png_data.startswith(_SIGNATURE) or png_data[12:16] != b'IHDR':
        raise ValueError('Cannot attach resolution metadata to non-PNG bytes')
    if physical_density_chunk(png_data) is not None:
        raise ValueError('A newly encoded PNG unexpectedly already contains pHYs')
    ihdr_end = len(_SIGNATURE) + 12 + int.from_bytes(png_data[8:12], 'big')
    tag = b'pHYs'
    chunk = struct.pack('>I',9) + tag + density + struct.pack('>I', zlib.crc32(tag+density)&0xffffffff)
    return png_data[:ihdr_end] + chunk + png_data[ihdr_end:]


def native_png_bytes(image: Image.Image, *, preserve_dpi_from: bytes | None = None,
                     fallback_dpi_from: bytes | None = None) -> bytes:
    """Encode pixels as PNG and retain source DPI, repairing only if missing."""
    density = (physical_density_from_image(preserve_dpi_from)
               if preserve_dpi_from is not None else None)
    if density is None and fallback_dpi_from is not None:
        density = physical_density_from_image(fallback_dpi_from)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return append_physical_density(buffer.getvalue(), density)
