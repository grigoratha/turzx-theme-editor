"""Offline themed icons via QtAwesome (Material, Phosphor, Font Awesome).

QtAwesome supplies licensed Material Design Icons when installed. If a portable
runtime is missing QtAwesome, the app uses bundled original vector-style PNG
pictograms (not letters). No CDN access or font assets are shipped.
"""

from pathlib import Path

try:
    import qtawesome as qta
except ImportError:
    qta = None


ICONS = {
    "app": "mdi6.cube-outline",
    "info": "information-outline",
    "document_theme": "mdi.monitor-edit",
    "properties": "tune-variant",
    "color_picker": "eyedropper-variant",
    "widget_browser": "cube-outline",
    "dock": "window-restore",
    "search": "magnify",
    "filter": "filter-variant",
    "new": "plus-circle-outline",
    "open_data": "folder-open-outline",
    "save_data": "content-save-outline",
    "open_json": "folder-open-outline",
    "save_json": "content-save-outline",
    "export_yaml": "file-code-outline",
    "zoom_in": "magnify-plus-outline",
    "zoom_out": "magnify-minus-outline",
    "fit": "fit-to-screen-outline",
    "preview": "monitor-dashboard",
    "preview_refresh_ports": "refresh",
    "preview_connect": "lan-connect",
    "preview_disconnect": "lan-disconnect",
    "preview_send": "send",
    "category_CPU": "ph.cpu",
    "category_GPU": "expansion-card",
    "category_RAM": "fa6s.memory",
    "category_STORAGE": "database-outline",
    "category_NETWORK": "wifi",
    "category_COMMON": "view-grid-outline",
    "category_CLOCK": "clock-outline",
    "category_WEATHER": "weather-partly-cloudy",
    "category_AUDIO": "volume-high",
    "expand": "chevron-down",
    "collapse": "chevron-right",
    "widget_CpuLoad": "mdi.chip",
    "widget_CpuPower": "lightning-bolt-outline",
    "widget_CpuFreq": "sine-wave",
    "widget_CpuTemp": "thermometer",
    "widget_CpuFan": "fan",
    "widget_GpuLoad": "mdi.chip",
    "widget_GpuRam": "fa5s.memory",
    "widget_GpuTemp": "thermometer",
    "widget_GpuFan": "fan",
    "widget_RamLoad": "mdi.chip",
    "widget_RamValue": "fa5s.memory",
    "widget_InternetUp": "arrow-up-bold",
    "widget_InternetDown": "arrow-down-bold",
    "widget_HDDLoad": "mdi.chip",
    "widget_HDDTemp": "thermometer",
    "widget_CommonText": "format-text",
    "widget_CommonStaticText": "format-text",
    "widget_CommonImage": "image-outline",
    "widget_CommonCard": "mdi6.card-bulleted-outline",
    "widget_Date": "calendar-month-outline",
    "widget_Time": "clock-outline",
    "widget_Weather": "weather-partly-cloudy",
    "widget_Volume": "volume-high",
    "theme_settings": "msc.symbol-color",
    "application_settings": "msc.settings",
    "workspace_delete": "mdi.delete",
    "workspace_clear": "mdi.delete-sweep",
    "eye_open": "ei.eye-open",
    "eye_closed": "ei.eye-close",
    "lock_closed": "lock-outline",
    "lock_open": "lock-open-variant-outline",
    "widget_GpuRamLoad": "fa5s.memory",
    "layer_image": "image-outline",
    "layer_text": "format-text",
    "layer_bar": "ri.bar-chart-horizontal-fill",
    "layer_arc": "chart-donut",
    "delete": "delete-outline",
    "duplicate": "content-copy",
    "clear": "delete-sweep-outline",
}


def material_icon(key: str, color: str = "#d8f6ff"):
    """Return the Material icon, or a real offline pictogram if unavailable.

    We never fall back to letter badges for known UI/category icon keys.
    """
    if key not in ICONS:
        return None
    if qta is not None:
        try:
            icon = qta.icon(
                ICONS[key] if "." in ICONS[key] else "mdi6." + ICONS[key],
                color=color,
                color_active=color,
                color_disabled="#697489",
            )
            if not icon.isNull():
                return icon
        except Exception:
            # QtAwesome raises a generic Exception for an unknown icon name.
            # Never prevent the editor from opening due to a missing glyph.
            pass

    from PySide6.QtGui import QIcon
    path = Path(__file__).parent / 'assets' / 'ui_icons' / (key + '.png')
    if path.is_file():
        icon = QIcon(str(path))
        if not icon.isNull():
            return icon
    return None
