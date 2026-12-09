"""Independent Python implementation of Turing Smart Screen Rev A image transport.

Public wire protocol cross-checked against Libre Panel's Rev A driver:
https://github.com/syntensa/libre-panel/blob/main/rust/devices/src/serial_panel.rs

No serial port is opened or written to on import. User must select the
correct model and COM port explicitly. The native .data format is untouched.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from PIL import Image

CMD_HELLO = 69
CMD_SCREEN_ON = 109
CMD_BRIGHTNESS = 110
CMD_ORIENTATION = 121
CMD_BITMAP = 197
PORTRAIT = (320, 480)
LANDSCAPE = (480, 320)
MAX_RECTS = 4


@dataclass(frozen=True)
class Rect:
    """Half-open box; right/bottom pixels are NOT included."""
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def area(self) -> int:
        return (self.x1 - self.x0) * (self.y1 - self.y0)

    def union(self, other: "Rect") -> "Rect":
        return Rect(min(self.x0, other.x0), min(self.y0, other.y0),
                    max(self.x1, other.x1), max(self.y1, other.y1))


@dataclass(frozen=True)
class ImageUpdate:
    rects: tuple[Rect, ...]
    payload_bytes: int
    skipped: bool
    full_frame: bool


def make_header(command: int, x: int = 0, y: int = 0,
                end_x: int = 0, end_y: int = 0) -> bytes:
    """Six-byte Rev A packet; rectangle endpoints on the wire are inclusive."""
    if not 0 <= command <= 255 or any(not 0 <= a <= 1023 for a in (x, y, end_x, end_y)):
        raise ValueError("Invalid Rev A command or coordinate (0..1023)")
    return bytes((x >> 2, ((x & 3) << 6) | (y >> 4),
                  ((y & 15) << 4) | (end_x >> 6),
                  ((end_x & 63) << 2) | (end_y >> 8), end_y & 255,
                  command))


def make_orientation_packet(size: tuple[int, int]) -> bytes:
    if size not in (LANDSCAPE, PORTRAIT):
        raise ValueError("Only 480x320 landscape or 320x480 portrait is supported")
    w, h = size
    rotation = 102 if size == LANDSCAPE else 100
    return make_header(CMD_ORIENTATION) + bytes((rotation, w >> 8, w & 255,
                                                  h >> 8, h & 255)) + bytes(5)


def encode_rgb565_le(image: Image.Image) -> bytes:
    """RGB to LE RGB565, row-major; no padding or resizing."""
    rgb = image.convert("RGB")
    source = rgb.tobytes()
    dst = bytearray(len(source) // 3 * 2)
    j = 0
    for i in range(0, len(source), 3):
        r, g, b = source[i], source[i + 1], source[i + 2]
        v = (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)
        dst[j] = v & 255
        dst[j + 1] = v >> 8
        j += 2
    return bytes(dst)


def _runs(flags: list[bool], tolerance: int = 1) -> list[tuple[int, int]]:
    active = [i for i, present in enumerate(flags) if present]
    if not active:
        return []
    groups = []
    start = end = active[0]
    for i in active[1:]:
        if i - end <= tolerance + 1:
            end = i
        else:
            groups.append((start, end + 1))
            start = end = i
    groups.append((start, end + 1))
    return groups


def diff_regions(previous: bytes | None, current: bytes, width: int,
                 height: int, max_rects: int = MAX_RECTS) -> tuple[Rect, ...]:
    """Find exact modified RGB565 pixels; group into up to max_rects boxes.

    Gaps inside rectangle groups may cause extra pixels to be resent, never
    omitted. Full-frame updates are preferred when cheaper than split boxes.
    """
    n = width * height * 2
    if width <= 0 or height <= 0 or max_rects < 1 or len(current) != n:
        raise ValueError("Invalid RGB565 image dimensions")
    whole = Rect(0, 0, width, height)
    if previous is None or len(previous) != n:
        return (whole,)
    if previous == current:
        return ()
    row_flags = [previous[y*width*2:(y+1)*width*2] != current[y*width*2:(y+1)*width*2]
                 for y in range(height)]
    regions: list[Rect] = []
    for y0, y1 in _runs(row_flags, tolerance=1):
        col_flags = [False] * width
        for y in range(y0, y1):
            row = y*width*2
            if not row_flags[y]:
                continue
            for x in range(width):
                off = row + x * 2
                if current[off:off+2] != previous[off:off+2]:
                    col_flags[x] = True
        regions.extend(Rect(x0, y0, x1, y1) for x0, x1 in _runs(col_flags, tolerance=1))
    # Merge boxes with least area penalty until the set is small enough.
    while len(regions) > max_rects:
        i, j = min(((i, j) for i in range(len(regions)) for j in range(i+1, len(regions))),
                   key=lambda pair: (regions[pair[0]].union(regions[pair[1]]).area
                                     - regions[pair[0]].area - regions[pair[1]].area))
        combined = regions[i].union(regions[j])
        regions = [r for k, r in enumerate(regions) if k not in (i, j)]
        regions.append(combined)
    # Pixel bytes + 6-byte header per region.
    if sum(2 * r.area + 6 for r in regions) >= 2 * whole.area + 6:
        return (whole,)
    return tuple(sorted(regions, key=lambda r: (r.y0, r.x0)))


def extract_region(pixels: bytes, width: int, rect: Rect) -> bytes:
    """Pack a region row-major without row padding (RGB565 LE)."""
    stride = width * 2
    return b"".join(pixels[y*stride + rect.x0*2:y*stride + rect.x1*2]
                    for y in range(rect.y0, rect.y1))


class Transport(Protocol):
    def write(self, data: bytes) -> int | None: ...
    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


class RevASession:
    """One explicitly opened Rev A connection. No automatic device scanning.

    Call open_port('COMx') to use real hardware, or provide a mock transport
    directly for offline tests. Preview frames never modify theme files.
    """
    def __init__(self, transport: Transport, *, chunk_size: int = 3840,
                 do_handshake: bool = True):
        if chunk_size < 2 or chunk_size % 2:
            raise ValueError("chunk_size must be positive and RGB565-aligned")
        self.transport = transport
        self.chunk_size = chunk_size
        self._closed = False
        self._orientation: tuple[int, int] | None = None
        self._last_frame: bytes | None = None
        self._last_rotation: int | None = None
        if do_handshake:
            self._write(bytes([CMD_HELLO] * 6))
            self.identification_reply = self.transport.read(6)
            # Rev A Turing 3.5 panels may give no HELLO reply. Known
            # 5-inch/7-inch replies are rejected rather than sent 3.5-inch frames.
            if self.identification_reply in (bytes([2]) * 6, bytes([3]) * 6):
                raise ValueError("Different Rev A screen size detected; 3.5-inch driver refused")
            self._write(make_header(CMD_SCREEN_ON))
        else:
            self.identification_reply = b""

    @classmethod
    def open_port(cls, name: str, *, chunk_size: int = 3840) -> "RevASession":
        if not name or not isinstance(name, str):
            raise ValueError("Select a specific serial COM port")
        try:
            import serial  # optional, runtime-only dependency
        except ImportError as exc:
            raise RuntimeError("pyserial missing: pip install pyserial") from exc
        link = serial.Serial(port=name, baudrate=115200, timeout=0.25,
                             write_timeout=5.0, rtscts=True)
        try:
            if hasattr(link, "reset_input_buffer"):
                link.reset_input_buffer()
            return cls(link, chunk_size=chunk_size)
        except Exception:
            link.close()
            raise

    def _write(self, data: bytes) -> None:
        if self._closed:
            raise RuntimeError("Device connection is closed")
        # Handle a transport that writes only part of the buffer.
        view = memoryview(data)
        while view:
            size = self.transport.write(view.tobytes())
            if size is None:
                return  # mocks may follow write-only semantics
            if not isinstance(size, int) or size <= 0:
                raise OSError("Serial port failed to send the entire packet")
            view = view[size:]

    def set_brightness(self, percentage: int) -> None:
        if not isinstance(percentage, int) or not 0 <= percentage <= 100:
            raise ValueError("Brightness must be 0..100 percent")
        # Revision A scale is inverted: 255 = off, 0 = full.
        level = int(255 - (percentage / 100) * 255)
        self._write(make_header(CMD_BRIGHTNESS, x=level))

    def send_image(self, image: Image.Image, *, full: bool = False,
                   rotation: int = 0) -> ImageUpdate:
        """Transmit the canvas with an optional 180-degree display correction.

        Rotation applies only to outbound pixels, never the source Image, the
        editor's locked canvas orientation, or native .data serialization.
        """
        if rotation not in (0, 180) or isinstance(rotation, bool):
            raise ValueError("Display rotation must be either 0 or 180 degrees")
        if image.size not in (LANDSCAPE, PORTRAIT):
            raise ValueError(f"Invalid preview size {image.size}; use exactly 480x320 or 320x480")
        if self._closed:
            raise RuntimeError("Device connection is closed")
        if self._orientation is not None and image.size != self._orientation:
            raise ValueError("Orientation is locked for this connection; disconnect first")
        # Software correction is safer than changing the firmware orientation
        # command: 180 degrees keeps the same width/height and rectangle axes.
        outgoing = image.transpose(Image.Transpose.ROTATE_180) if rotation == 180 else image
        pixels = encode_rgb565_le(outgoing)
        w, h = image.size
        regions = diff_regions(
            None if full or self._last_rotation != rotation else self._last_frame,
            pixels, w, h)
        if not regions:
            return ImageUpdate((), 0, True, False)
        count = 0
        try:
            if self._orientation is None:
                self._write(make_orientation_packet(image.size))
                self._orientation = image.size
                # Always transmit full frame on initial orientation change.
                regions = (Rect(0, 0, w, h),)
            for box in regions:
                header = make_header(CMD_BITMAP, box.x0, box.y0,
                                     box.x1 - 1, box.y1 - 1)
                self._write(header)
                count += len(header)
                sub = extract_region(pixels, w, box)
                for offset in range(0, len(sub), self.chunk_size):
                    chunk = sub[offset:offset+self.chunk_size]
                    self._write(chunk)
                    count += len(chunk)
        except Exception:
            self._last_frame = None  # force complete recovery frame after any failed transfer
            raise
        self._last_frame = pixels
        self._last_rotation = rotation
        is_full = len(regions) == 1 and regions[0] == Rect(0, 0, w, h)
        return ImageUpdate(tuple(regions), count, False, is_full)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.transport.close()  # do not blank panel automatically

    def __enter__(self) -> "RevASession":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
