"""User-selected toolbar artwork, loaded asynchronously and cached locally.

The app stays fully usable offline with its built-in vector fallback icons.
Icon downloads are optional, do not block startup, and never affect native themes.
"""
from __future__ import annotations

import os
import pathlib
import threading
import urllib.request

from PySide6.QtCore import QObject, Signal


# Icons from the links chosen by the project owner (CDN PNG variants).
ICON_URLS = {
    'app': 'https://cdn-icons-png.flaticon.com/512/751/751356.png',
    'new': 'https://cdn-icons-png.flaticon.com/512/6488/6488544.png',
    'open_data': 'https://cdn-icons-png.flaticon.com/512/6488/6488526.png',
    'open_json': 'https://cdn-icons-png.flaticon.com/512/6488/6488526.png',
    'save_data': 'https://cdn-icons-png.flaticon.com/512/6453/6453675.png',
    'save_json': 'https://cdn-icons-png.flaticon.com/512/6453/6453675.png',
    'export_yaml': 'https://cdn-icons-png.flaticon.com/512/14930/14930197.png',
    'zoom_out': 'https://cdn-icons-png.flaticon.com/512/6791/6791693.png',
    'zoom_in': 'https://cdn-icons-png.flaticon.com/512/6791/6791693.png',
    'fit': 'https://cdn-icons-png.flaticon.com/512/6488/6488533.png',
    'category_CPU': 'https://cdn-icons-png.flaticon.com/512/6848/6848832.png',
    'category_GPU': 'https://cdn-icons-png.flaticon.com/512/6453/6453683.png',
    'category_RAM': 'https://cdn-icons-png.flaticon.com/512/6453/6453681.png',
    'category_STORAGE': 'https://cdn-icons-png.flaticon.com/512/6468/6468985.png',
    'category_NETWORK': 'https://cdn-icons-png.flaticon.com/512/7204/7204449.png',
    'category_COMMON': 'https://cdn-icons-png.flaticon.com/512/6488/6488579.png',
    'category_CLOCK': 'https://cdn-icons-png.flaticon.com/512/6669/6669978.png',
    'category_WEATHER': 'https://cdn-icons-png.flaticon.com/512/7236/7236728.png',
    'category_AUDIO': 'https://cdn-icons-png.flaticon.com/512/6488/6488609.png',
}


def _icon_cache_directory() -> pathlib.Path:
    local = os.environ.get('LOCALAPPDATA')
    if local:
        return pathlib.Path(local) / 'TuringThemeStudio' / 'toolbar-icons'
    return pathlib.Path.home() / '.cache' / 'TuringThemeStudio' / 'toolbar-icons'


def _is_png(data: bytes) -> bool:
    # Reject web server error documents rather than passing invalid bytes to Qt.
    return 32 <= len(data) <= 1_500_000 and data.startswith(b'\x89PNG\r\n\x1a\n')


class ToolbarIconLoader(QObject):
    """Emits PNG bytes from worker threads; caller creates QPixmaps on GUI thread."""

    icon_ready = Signal(str, bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._threads = []

    def start(self):
        unique_urls: dict[str, list[str]] = {}
        for name, url in ICON_URLS.items():
            unique_urls.setdefault(url, []).append(name)
        for url, names in unique_urls.items():
            thread = threading.Thread(target=self._load, args=(url, tuple(names)),
                                      name='theme-studio-icon', daemon=True)
            self._threads.append(thread)
            thread.start()

    def _load(self, url: str, names: tuple[str, ...]):
        filename = url.rsplit('/', 1)[-1]
        if not (filename.endswith('.png') and filename[:-4].isdigit()):
            return
        cache = _icon_cache_directory() / filename
        data = None
        try:
            data = cache.read_bytes()
            if not _is_png(data):
                data = None
        except OSError:
            pass
        if data is None:
            try:
                request = urllib.request.Request(
                    url, headers={'User-Agent': 'Mozilla/5.0 (TuringThemeStudio)'})
                with urllib.request.urlopen(request, timeout=7) as reply:
                    data = reply.read(1_500_001)
                if not _is_png(data):
                    return
                try:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    cache.write_bytes(data)
                except OSError:
                    pass  # Still display the artwork when the cache is read-only.
            except (OSError, ValueError, TimeoutError):
                return  # Fall back to the existing built-in icon, without popup.
        for name in names:
            self.icon_ready.emit(name, data)
