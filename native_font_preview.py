"""Read font data from a *user-supplied* stock Turing executable.

No font data is distributed with Theme Studio. This file locates embedded
TrueType tables without loading or executing the original .NET assembly.
"""
from __future__ import annotations

from pathlib import Path
import os
import struct

MAX_EXE_SIZE = 80 * 1024 * 1024
MAX_FONT_SIZE = 5 * 1024 * 1024


def _embedded_sfnt_at(blob: bytes, start: int):
    """Return (font bytes, family name) for a well-formed sfnt at an offset."""
    if start + 12 > len(blob) or blob[start:start+4] != b'\x00\x01\x00\x00':
        return None
    n = struct.unpack_from('>H', blob, start + 4)[0]
    if not (4 <= n <= 80) or start + 12 + n * 16 > len(blob):
        return None
    tables = {}
    end = 12 + n * 16
    for i in range(n):
        pos = start + 12 + 16 * i
        tag = blob[pos:pos+4]
        offset, length = struct.unpack_from('>II', blob, pos + 8)
        if length == 0 or offset < 12 + 16 * n or offset + length > MAX_FONT_SIZE:
            return None
        if start + offset + length > len(blob):
            return None
        tables[tag] = (offset, length)
        end = max(end, offset + length)
    if not all(key in tables for key in (b'head', b'name', b'cmap', b'glyf', b'loca')):
        return None
    offset, length = tables[b'name']
    name_table = blob[start+offset:start+offset+length]
    if len(name_table) < 6:
        return None
    count = struct.unpack_from('>H', name_table, 2)[0]
    string_offset = struct.unpack_from('>H', name_table, 4)[0]
    family = None
    for i in range(min(count, 100)):
        at = 6 + 12*i
        if at + 12 > len(name_table):
            break
        platform, encoding, language, name_id, slen, soff = struct.unpack_from('>HHHHHH', name_table, at)
        if name_id != 1 or string_offset + soff + slen > len(name_table):
            continue
        name_bytes = name_table[string_offset + soff:string_offset + soff+slen]
        try:
            family = name_bytes.decode('utf-16-be' if platform in (0, 3) else 'latin1')
        except UnicodeError:
            continue
        if family:
            break
    return blob[start:start+end], family


def extract_named_font(executable: bytes, family: str = 'GeForce') -> bytes | None:
    """Return font bytes only when their internal family name matches."""
    start = 0
    needle = b'\x00\x01\x00\x00'
    while True:
        start = executable.find(needle, start)
        if start < 0:
            return None
        found = _embedded_sfnt_at(executable, start)
        if found and found[1] and found[1].casefold() == family.casefold():
            return found[0]
        start += 4


def find_stock_executable() -> Path | None:
    candidates = []
    for key in ('ProgramFiles', 'ProgramFiles(x86)'):
        base = os.environ.get(key)
        if base:
            candidates.append(Path(base) / 'Turing Smart Screen' / 'UsbMonitor.exe')
    # Common user-installed software location; no unbounded disk traversal.
    candidates.append(Path('C:/Program Files/Turing Smart Screen/UsbMonitor.exe'))
    candidates.append(Path('C:/Program Files (x86)/Turing Smart Screen/UsbMonitor.exe'))
    return next((p for p in candidates if p.is_file()), None)


def load_stock_font_bytes(path: str | Path) -> bytes:
    """A bounded, nonexecuting read of the stock application's embedded font."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX_EXE_SIZE:
        raise ValueError('Select the original UsbMonitor.exe (file missing or too large)')
    raw = p.read_bytes()
    if raw[:2] != b'MZ':
        raise ValueError('Selected file is not a Windows executable')
    font_data = extract_named_font(raw)
    if not font_data:
        raise ValueError('No GeForce TrueType resource found in selected application')
    return font_data


def native_text_layout(text: str, data: dict) -> dict:
    """Deterministic glyph advances and ink target in native screen pixels.

    This is based on serialized font fields. It is not a claim about exact
    baseline/vertical anchor semantics of the original app.
    """
    font_size = max(1, int(data.get('font_size', 18)))
    glyph_width = max(1, int(data.get('native_glyph_width') or round(font_size * .55)))
    glyph_height = max(1, int(data.get('native_glyph_height') or round(font_size * .72)))
    advance = max(1, int(data.get('font_spacing') or glyph_width))
    length = len(str(text))
    width = max(1, (length - 1) * advance + glyph_width) if length else 1
    return dict(width=width, height=glyph_height, advance=advance,
                glyph_width=glyph_width, glyph_height=glyph_height)


def load_named_stock_font_bytes(path: str | Path, family: str) -> bytes | None:
    """Read an optional embedded font by family without executing the app."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX_EXE_SIZE:
        raise ValueError('Selected stock application is missing or too large')
    blob = p.read_bytes()
    if blob[:2] != b'MZ':
        raise ValueError('Selected file is not a Windows executable')
    return extract_named_font(blob, family)
