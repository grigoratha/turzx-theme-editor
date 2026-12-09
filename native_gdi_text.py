"""M7: Windows GDI+ rasterization for native long-string theme elements.

The original stock application is a Windows System.Drawing/GDI+ program.  It
renders text to GDI+ bitmaps at 72 DPI using FontStyle.Bold and
TextRenderingHint.AntiAlias, not Qt's per-glyph reference-'8' stretch.

This module calls the Windows operating system's gdiplus.dll; it never loads
or executes UsbMonitor.exe. GeForce bytes are read from the user's existing
installed stock executable, retained only in private process memory, and are
never exported into a theme or archive.

IMPORTANT: independent of the .data serializer.  The 72 DPI, point-unit,
font-style and DrawString choices are from inspected native IL.  The mapping
of isLongStr to this exact GDI+ branch is a TESTABLE HYPOTHESIS: a future
Windows screenshot comparison is necessary before calling it pixel-perfect.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
from ctypes import wintypes
import os
import threading

from native_font_preview import load_named_stock_font_bytes


# 32-bit GDI+ PixelFormat32bppARGB, raw memory is BGRA on little-endian Windows.
PIXEL_FORMAT_32_ARGB = 0x26200A
IMAGE_LOCK_READ = 1
FONT_STYLE_BOLD = 1
GRAPHICS_UNIT_POINT = 3
GDI_TEXT_ANTIALIAS = 4
NATIVE_RESOLUTION_DPI = 72.0


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [('GdiplusVersion', ctypes.c_uint32),
                ('DebugEventCallback', ctypes.c_void_p),
                ('SuppressBackgroundThread', wintypes.BOOL),
                ('SuppressExternalCodecs', wintypes.BOOL)]


class RectF(ctypes.Structure):
    _fields_ = [('X', ctypes.c_float), ('Y', ctypes.c_float),
                ('Width', ctypes.c_float), ('Height', ctypes.c_float)]


class Rect(ctypes.Structure):
    _fields_ = [('X', ctypes.c_int), ('Y', ctypes.c_int),
                ('Width', ctypes.c_int), ('Height', ctypes.c_int)]


class BitmapData(ctypes.Structure):
    _fields_ = [('Width', ctypes.c_uint), ('Height', ctypes.c_uint),
                ('Stride', ctypes.c_int), ('PixelFormat', ctypes.c_int),
                ('Scan0', ctypes.c_void_p), ('Reserved', ctypes.c_size_t)]


class GdiPlusError(RuntimeError):
    pass


def native_text_is_long(name: str, data: dict) -> bool:
    """Use the actual imported TItem flag, not a Date-only label workaround.

    Defaults are solely for newly-created widgets, which have no NRBF TItem
    metadata until mapped into a native slot. Explicit False must win over
    name-based defaults, including for unexpected stock-theme combinations.
    """
    if 'native_is_long_string' in data:
        return bool(data['native_is_long_string'])
    return (name in ('Date', 'Weather', 'CommonText')
            or name.startswith('userDefine')
            or name.startswith('CommonText_'))


def long_text_preview_extent(text: str, font_size: int) -> tuple[int, int]:
    """Conservative, nonclipping bounds; actual ink depends on native GDI+."""
    size = max(1, int(font_size))
    return (max(12, int(len(str(text))*size*1.12 + size*1.5)),
            max(12, int(size*2.7)))


class WindowsGdiPlusText:
    """GDI+ rasterizer with process-lifetime private font registrations.

    No shared state with native serialization. All calls are bounded and
    guarded by a lock because the stock GDI+ raster objects are not shared
    across simultaneous painting threads.
    """
    def __init__(self):
        if os.name != 'nt':
            raise OSError('Native GDI+ text rendering is available on Windows only')
        self.dll = ctypes.WinDLL('gdiplus.dll')
        self._lock = threading.RLock()
        self._token = ctypes.c_size_t(0)
        self._fonts: dict[str, tuple[ctypes.c_void_p, ctypes.Array]] = {}
        self._cache = OrderedDict()
        self._collection = ctypes.c_void_p()
        self._bind_api()
        inp = GdiplusStartupInput(1, None, False, False)
        self._check(self._startup(ctypes.byref(self._token), ctypes.byref(inp), None), 'GdiplusStartup')
        self._check(self._new_collection(ctypes.byref(self._collection)), 'NewPrivateFontCollection')

    def _api(self, name, args, restype=ctypes.c_int):
        function = getattr(self.dll, name)
        function.argtypes = args
        function.restype = restype
        return function

    def _bind_api(self):
        P = ctypes.c_void_p
        U = ctypes.c_uint
        I = ctypes.c_int
        F = ctypes.c_float
        self._startup = self._api('GdiplusStartup', [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(GdiplusStartupInput), P])
        self._new_collection = self._api('GdipNewPrivateFontCollection', [ctypes.POINTER(P)])
        self._add_font = self._api('GdipPrivateAddMemoryFont', [P, P, I])
        self._font_family = self._api('GdipCreateFontFamilyFromName', [ctypes.c_wchar_p, P, ctypes.POINTER(P)])
        self._delete_family = self._api('GdipDeleteFontFamily', [P])
        self._create_font = self._api('GdipCreateFont', [P, F, I, I, ctypes.POINTER(P)])
        self._delete_font = self._api('GdipDeleteFont', [P])
        self._new_bitmap = self._api('GdipCreateBitmapFromScan0', [I, I, I, I, P, ctypes.POINTER(P)])
        self._set_dpi = self._api('GdipBitmapSetResolution', [P, F, F])
        self._delete_image = self._api('GdipDisposeImage', [P])
        self._graphics = self._api('GdipGetImageGraphicsContext', [P, ctypes.POINTER(P)])
        self._clear = self._api('GdipGraphicsClear', [P, U])
        self._delete_graphics = self._api('GdipDeleteGraphics', [P])
        self._text_hint = self._api('GdipSetTextRenderingHint', [P, I])
        self._smoothing = self._api('GdipSetSmoothingMode', [P, I])
        self._interpolation = self._api('GdipSetInterpolationMode', [P, I])
        self._compositing = self._api('GdipSetCompositingQuality', [P, I])
        self._solid_brush = self._api('GdipCreateSolidFill', [U, ctypes.POINTER(P)])
        self._delete_brush = self._api('GdipDeleteBrush', [P])
        self._format = self._api('GdipCreateStringFormat', [I, U, ctypes.POINTER(P)])
        self._delete_format = self._api('GdipDeleteStringFormat', [P])
        self._draw = self._api('GdipDrawString', [P, ctypes.c_wchar_p, I, P, ctypes.POINTER(RectF), P, P])
        self._lock_bitmap = self._api('GdipBitmapLockBits', [P, ctypes.POINTER(Rect), U, I, ctypes.POINTER(BitmapData)])
        self._unlock_bitmap = self._api('GdipBitmapUnlockBits', [P, ctypes.POINTER(BitmapData)])

    @staticmethod
    def _check(status, operation):
        if status:
            raise GdiPlusError(f'{operation}: GDI+ status {status}')

    def register_stock_fonts(self, stock_exe: str):
        """Extract and register authentic font faces in memory, never on disk."""
        with self._lock:
            for name in ('GeForce', 'Roboto'):
                raw = load_named_stock_font_bytes(stock_exe, name)
                if raw:
                    buffer = ctypes.create_string_buffer(raw)
                    self._check(self._add_font(self._collection, buffer, len(raw)), 'PrivateAddMemoryFont')
                    # Buffer must outlive GDI+ private font collection.
                    self._fonts[name] = (self._collection, buffer)
            if 'GeForce' not in self._fonts:
                raise GdiPlusError('The original GeForce font resource was not found')

    def render(self, text: str, font_size: int, color: str, family='GeForce') -> tuple[int, int, bytes]:
        """Return (width,height,ARGB32 little-endian raster), origin intact.

        Origin (0,0) is NOT cropped to the first ink pixel: the GDI+ font
        ascender/leading is the point of this calibration. RGB channels are
        premultiplied only by the Qt compositor, not this source bitmap.
        """
        if not isinstance(text, str):
            text = str(text)
        if not text:
            return (1, 1, bytes(4))
        font_size = max(1, min(200, int(font_size)))
        if not isinstance(color, str) or not color.startswith('#') or len(color) != 7:
            raise ValueError('color must be #RRGGBB')
        argb = 0xff000000 | int(color[1:], 16)
        family = family if family in self._fonts else 'GeForce'
        key = (text, font_size, argb, family)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            extent = long_text_preview_extent(text, font_size)
            w = min(2048, extent[0]); h = min(256, extent[1])
            if len(text) > 160:
                raise ValueError('Native text preview is limited to 160 characters')
            family_obj = ctypes.c_void_p()
            font_obj = ctypes.c_void_p()
            bitmap = ctypes.c_void_p()
            graphics = ctypes.c_void_p()
            brush = ctypes.c_void_p()
            fmt = ctypes.c_void_p()
            try:
                self._check(self._font_family(family, self._collection, ctypes.byref(family_obj)), 'CreateFontFamily')
                self._check(self._create_font(family_obj, float(font_size), FONT_STYLE_BOLD,
                                              GRAPHICS_UNIT_POINT, ctypes.byref(font_obj)), 'CreateFont')
                self._check(self._new_bitmap(w, h, 0, PIXEL_FORMAT_32_ARGB,
                                             None, ctypes.byref(bitmap)), 'CreateBitmap')
                self._check(self._set_dpi(bitmap, NATIVE_RESOLUTION_DPI,
                                          NATIVE_RESOLUTION_DPI), 'BitmapSetResolution')
                self._check(self._graphics(bitmap, ctypes.byref(graphics)), 'GetImageGraphicsContext')
                self._check(self._clear(graphics, 0), 'GraphicsClear')
                self._check(self._smoothing(graphics, 2), 'SetSmoothingMode')
                self._check(self._interpolation(graphics, 7), 'SetInterpolationMode')
                self._check(self._compositing(graphics, 2), 'SetCompositingQuality')
                self._check(self._text_hint(graphics, GDI_TEXT_ANTIALIAS), 'SetTextRenderingHint')
                self._check(self._solid_brush(argb, ctypes.byref(brush)), 'CreateSolidFill')
                self._check(self._format(0, 0, ctypes.byref(fmt)), 'CreateStringFormat')
                # Native DrawString(float x,float y,StringFormat) uses a zero-
                # sized origin rect, not a rectangle cropped to glyph ink.
                origin = RectF(0.0, 0.0, 0.0, 0.0)
                self._check(self._draw(graphics, text, len(text), font_obj,
                                       ctypes.byref(origin), fmt, brush), 'DrawString')
                region = Rect(0, 0, w, h)
                locked = BitmapData()
                self._check(self._lock_bitmap(bitmap, ctypes.byref(region), IMAGE_LOCK_READ,
                                              PIXEL_FORMAT_32_ARGB, ctypes.byref(locked)), 'LockBits')
                try:
                    stride = locked.Stride
                    if not locked.Scan0 or abs(stride) < w*4:
                        raise GdiPlusError('Unexpected bitmap memory layout')
                    rows = []
                    for row in range(h):
                        addr = locked.Scan0 + row*stride
                        rows.append(ctypes.string_at(addr, w*4))
                    pixels = b''.join(rows)
                finally:
                    self._check(self._unlock_bitmap(bitmap, ctypes.byref(locked)), 'UnlockBits')
                result = (w, h, pixels)
                self._cache[key] = result
                while len(self._cache) > 128:
                    self._cache.popitem(last=False)
                return result
            finally:
                if fmt: self._delete_format(fmt)
                if brush: self._delete_brush(brush)
                if graphics: self._delete_graphics(graphics)
                if bitmap: self._delete_image(bitmap)
                if font_obj: self._delete_font(font_obj)
                if family_obj: self._delete_family(family_obj)


_INSTANCE = None
_STATUS = 'inactive'


def register_native_gdi_plus(stock_exe: str) -> bool:
    """Register original font data; failures fall back to Qt and are reported."""
    global _INSTANCE, _STATUS
    if os.name != 'nt':
        _STATUS = 'not Windows'
        return False
    try:
        if _INSTANCE is None:
            _INSTANCE = WindowsGdiPlusText()
        _INSTANCE.register_stock_fonts(str(stock_exe))
        _STATUS = 'native GDI+ loaded'
        return True
    except (OSError, ValueError, GdiPlusError, ctypes.ArgumentError, AttributeError) as err:
        _STATUS = f'GDI+ unavailable: {err}'
        return False


def native_gdi_status() -> str:
    return _STATUS


def raster_ink_bounds(raster: tuple[int, int, bytes]) -> tuple[int, int, int, int]:
    """Visible pixel rectangle (left, top, right, bottom), right/bottom exclusive.

    GDI+ raster images deliberately retain transparent native ascent and
    left-bearing pixels.  This computes the actual shape bounds for Qt's
    QGraphicsItem region instead of treating a 2-kilopixel transparent backing
    raster as a clickable/paintable component.
    """
    width, height, pixels = raster
    if width < 1 or height < 1 or len(pixels) != width * height * 4:
        raise ValueError('Invalid native text pixel buffer')
    alpha = memoryview(pixels)[3::4]
    left, top, right, bottom = width, height, 0, 0
    for y in range(height):
        row = alpha[y * width:(y + 1) * width]
        if not any(row):
            continue
        top = min(top, y)
        bottom = y + 1
        for x, opacity in enumerate(row):
            if opacity:
                left = min(left, x)
                right = max(right, x + 1)
    if right == 0:
        return (0, 0, 0, 0)
    return (left, top, right, bottom)


def raster_long_text(text: str, font_size: int, color: str):
    global _STATUS
    if _INSTANCE is None or _STATUS != 'native GDI+ loaded':
        return None
    try:
        return _INSTANCE.render(text, font_size, color)
    except (OSError, ValueError, GdiPlusError, ctypes.ArgumentError) as err:
        # Fail over to Qt; show a useful diagnostic in View -> Status.
        _STATUS = f'GDI+ render failed, Qt fallback: {err}'
        return None
