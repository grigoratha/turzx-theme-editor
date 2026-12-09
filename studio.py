"""Turing Theme Studio — Milestone 4 visual editor for stock 3.5-inch .data themes.

Windows desktop UI, built with Python + PySide6. The native exporter is the
scaffold-based theme_engine.py in the same folder (no unsafe BinaryFormatter).
"""
from __future__ import annotations

import json
import base64
import io
import re
import pathlib
import sys
import copy

from PySide6.QtCore import Qt, QPoint, QPointF, QRect, QRectF, QMimeData, Signal, QByteArray, QSettings, QSize, QTimer
from PySide6.QtGui import (
    QAction, QColor, QBrush, QPen, QFont, QFontMetricsF, QFontDatabase, QRawFont, QPainter, QPainterPath, QDrag, QKeySequence, QPixmap, QImage, QIcon, QLinearGradient
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QGraphicsScene, QGraphicsView, QGraphicsObject,
    QGraphicsRectItem, QGraphicsPixmapItem, QGraphicsItem, QDockWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QFormLayout, QGridLayout, QStackedWidget, QListWidget, QListWidgetItem, QPushButton, QLabel, QLineEdit,
    QSpinBox, QAbstractSpinBox, QComboBox, QFileDialog, QMessageBox, QToolBar,
    QInputDialog, QSplitter, QGroupBox, QCheckBox, QAbstractItemView, QTreeWidget, QTreeWidgetItem, QScrollArea, QSlider, QFrame, QSizePolicy, QToolButton, QStyledItemDelegate, QDialog, QStyle, QStyleOptionViewItem
)

from theme_engine import design_template, validate_design
from native_import import load_native
from native_export_v37 import export_v38
from preview_geometry import arc_bounds, arc_draw_start, arc_draw_span, arc_subdivision_segments
from canvas_resize import resized_properties
from native_arc_geometry import PREVIEW_RADIUS_RATIO
from zoom_steps import stepped_zoom
from native_font_preview import find_stock_executable, load_stock_font_bytes, native_text_layout
from native_font_metrics import EDITOR_FONT_SIZES, native_short_glyph_size
from native_clock_preview import widget_preview_text
from native_template_style import native_default_text_styles
from native_text_anchor import native_text_ink_offset
from native_gdi_text import native_text_is_long, register_native_gdi_plus, raster_long_text, raster_ink_bounds
from native_widget_catalog import (
    metric_for_native_slot, native_choices, choices_for_widget, first_unused_choice
)
from native_image_validation import encode_exact_canvas_png
from native_ui_image_composition import common_image_scene_z
from native_static_text import render_static_text
from native_common_text import first_free_user_text_slot, upgrade_common_texts
from brightness_config import find_stock_config
from stock_gradients import stock_gradient_files
from material_icons import material_icon
from native_icon_pack import icon_png_base64
from icon_browser import IconBrowserDialog
from ui_dialogs import (
    dialog_question, dialog_warning, dialog_error, dialog_information,
    dialog_open_file, dialog_save_file, dialog_select_directory, dialog_select_item,
)

STUDIO_VERSION = '0.45.49'

# All color illustrations have the same visible geometry across the inspectors.
COLOR_SWATCH_WIDTH = 34
COLOR_SWATCH_HEIGHT = 26

MIME = 'application/x-turing-widget'
STOCK_FONT_FAMILY = None  # Extracted in memory; no font files bundled.
STOCK_FALLBACK_FAMILY = None  # Roboto from the same user-supplied executable, if available.


def register_stock_font(path):
    """Register the source app's fonts without executing or saving them.

    GeForce is used for sensor digits. Roboto is the first fallback for
    characters outside GeForce's limited character map.
    """
    global STOCK_FONT_FAMILY, STOCK_FALLBACK_FAMILY
    raw = load_stock_font_bytes(path)
    family_id = QFontDatabase.addApplicationFontFromData(QByteArray(raw))
    if family_id < 0:
        raise ValueError('Qt could not register the embedded GeForce font')
    families = QFontDatabase.applicationFontFamilies(family_id)
    if not families:
        raise ValueError('Embedded font registered without a usable family')
    STOCK_FONT_FAMILY = families[0]
    STOCK_FALLBACK_FAMILY = None
    try:
        from native_font_preview import load_named_stock_font_bytes
        roboto = load_named_stock_font_bytes(path, 'Roboto')
        if roboto:
            roboto_id = QFontDatabase.addApplicationFontFromData(QByteArray(roboto))
            if roboto_id >= 0:
                fallback_families = QFontDatabase.applicationFontFamilies(roboto_id)
                if fallback_families:
                    STOCK_FALLBACK_FAMILY = fallback_families[0]
    except (OSError, ValueError):
        pass
    return STOCK_FONT_FAMILY


def preview_glyph_family(char, primary, fallback=None):
    """Select a Qt font with real coverage for this Unicode character.

    Qt's normal system fallback is retained when neither embedded face covers
    the glyph (e.g. Chinese characters). This is only preview behavior.
    """
    for family in (primary, fallback):
        if not family:
            continue
        candidate = QFont(family)
        candidate.setPixelSize(100)
        raw = QRawFont.fromFont(candidate)
        if raw.isValid() and raw.supportsCharacter(ord(char)):
            return family
    return fallback or primary or 'Segoe UI'

# Preview-only numeric samples, matched to the user-confirmed stock display
# *formats*. These are samples, not fixed-length input restrictions and not
# sensor data. Date/Time use the live clock unless explicitly overridden.
# 5 digits: CpuFan, GpuRam, GpuFan, RamValue
# 3 digits: CpuPower; 0.0: CpuFreq; 0.00: InternetUp/Down
# Other ordinary numeric metrics use a 2-digit sample.
SAMPLES = {
    'CpuTemp': '99', 'CpuLoad': '99', 'CpuFreq': '0.0', 'CpuFan': '99999',
    'CpuPower': '999', 'GpuTemp': '99', 'GpuLoad': '99', 'GpuRam': '99999',
    'GpuFan': '99999', 'RamLoad': '99', 'RamValue': '99999',
    'InternetUp': '0.00', 'InternetDown': '0.00',
    'Time': '18:42', 'Date': '2026/12/3', 'Weather': '99',
    'HDDTemp': '99', 'HDDLoad': '99', 'Volume': '99', 'VulomeLoad': '99',
    'GpuRamLoad': '99',
}

# All native metric Text widgets can use local preview-only sample strings.
# Never add these to the native widget model or to a saved JSON project.
# Historical preview/network/* settings are accepted for compatibility.
NETWORK_PREVIEW_FIELDS = (('InternetUp', 'Upload'), ('InternetDown', 'Download'))


def valid_network_preview_sample(value: str) -> bool:
    # Match the native-style numeric display without forcing leading zeroes.
    # Both single-number readings (0) and decimal samples (0.1, 80.0) work.
    return isinstance(value, str) and re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,2})?', value) is not None


def network_preview_right_inset(name: str, value: str, data: dict) -> int:
    """Preview-only alignment in the native 0.00-sized network readout field.

    In the native editor/screen a short reading occupies the *right* side of
    the 4-character numeric field. For example, 0.1 has one empty character
    cell to its left; the first digit is not painted at the stored X.

    This is based on the same native W/H and interval that determine the Qt
    short-text preview. It does not modify native coordinates, the serialized
    font or a user's custom Preview Value. Values longer than the reference
    field continue from the saved X rather than painting outside its bounds.
    """
    if name not in ('InternetUp', 'InternetDown') or native_text_is_long(name, data):
        return 0
    field_width = native_text_layout('0.00', data)['width']
    value_width = native_text_layout(str(value), data)['width']
    return max(0, int(field_width - value_width))


# Toolbox catalog: the only user-facing categories and elements, in display order.
# Native slot names are retained internally for compatibility with existing themes.
GROUPS = {
    'CPU': ['CpuLoad', 'CpuPower', 'CpuFreq', 'CpuTemp', 'CpuFan'],
    'GPU': ['GpuLoad', 'GpuRam', 'GpuTemp', 'GpuFan'],
    'RAM': ['RamLoad', 'RamValue'],
    'NETWORK': ['InternetUp', 'InternetDown'],
    'STORAGE': ['HDDLoad', 'HDDTemp'],
    'COMMON': ['CommonStaticText', 'CommonText', 'CommonIcon', 'CommonImage', 'CommonCard'],
    'CLOCK': ['Date', 'Time'],
    'WEATHER': ['Weather'],
    'AUDIO': ['Volume'],
}

# Editor chrome colors only. Native widget styles are not changed by this palette.
CATEGORY_ACCENTS = {
    'CPU': '#ffb34f', 'GPU': '#54db85', 'RAM': '#37c9e8',
    'NETWORK': '#12d6cc', 'STORAGE': '#b094ff', 'COMMON': '#fb83ac',
    'CLOCK': '#ffc04e', 'WEATHER': '#76c8f2', 'AUDIO': '#b887ff',
}
CATEGORY_GLYPHS = {
    'CPU': 'C', 'GPU': 'G', 'RAM': 'R', 'NETWORK': 'N',
    'STORAGE': 'S', 'COMMON': '+', 'CLOCK': 'T', 'WEATHER': 'W', 'AUDIO': '♪',
}

DISPLAY_NAMES = {
    'CpuLoad': 'CPU Load', 'CpuFreq': 'CPU Frequency',
    'CpuTemp': 'CPU Temperature', 'CpuFan': 'CPU Fan',
    'CpuPower': 'CPU Power', 'GpuLoad': 'GPU Load',
    'GpuRam': 'GPU VRAM', 'GpuTemp': 'GPU Temperature',
    'GpuFan': 'GPU Fan', 'RamLoad': 'RAM Load',
    'RamValue': 'RAM Used', 'InternetUp': 'Upload Speed',
    'InternetDown': 'Download Speed', 'HDDLoad': 'Disk Load',
    'HDDTemp': 'Disk Temperature', 'VulomeLoad': 'Volume',
    'GpuRamLoad': 'GPU VRAM', 'CommonText': 'Text (User Defined)',
    'CommonStaticText': 'Text (Static)',
    'CommonIcon': 'Icon', 'CommonImage': 'Image', 'CommonCard': 'Card', 'Date': 'Date', 'Time': 'Time',
    'Weather': 'Weather', 'Volume': 'Volume',
}



def available(orientation: str):
    out = {}
    for key in design_template(orientation)['available_slots']:
        kind, name = key.split(':', 1)
        out[key] = (kind, name)
    return out


def validate_project_widget_slots(design, native_slots):
    """Validate editor identities separately from finite native .data slots.

    Cards and Common Images are editor-only components that become UI bitmap
    pixels when exported. They must not be required to exist in the native
    Text/Bar/Arc catalog. The same kind:name identity still cannot be repeated
    because it is the key used by the canvas, layers and property inspector.
    """
    seen = set()
    for widget in design['widgets']:
        key = widget['kind'] + ':' + widget['name']
        if key in seen:
            raise ValueError(f'Duplicate widget identity in project: {key}')
        seen.add(key)
        if widget['kind'] not in ('custom', 'image', 'card', 'static_text') and key not in native_slots:
            raise ValueError(f'Unsupported native slot in project: {key}')


def pretty_name(name):
    import re
    if name == 'CommonText' or name.startswith('CommonText_'): return 'Text (User Defined)'
    if name == 'CommonStaticText' or name.startswith('CommonStaticText_'): return 'Text (Static)'
    if name == 'CommonIcon' or name.startswith('CommonIcon_'): return 'Icon'
    if name == 'CommonImage' or name.startswith('CommonImage_'): return 'Image'
    if name == 'CommonCard' or name.startswith('CommonCard_'): return 'Card'
    if name in DISPLAY_NAMES: return DISPLAY_NAMES[name]
    if name.startswith('userDefine'): return 'Text (User Defined)'
    text = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    text = text.replace('Internet Up', 'Upload Speed').replace('Internet Down', 'Download Speed')
    for acronym in ('Cpu', 'Gpu', 'Ram', 'Hdd'):
        text = re.sub(r'\b' + acronym + r'\b', acronym.upper(), text)
    text = re.sub(r'\bVolumn\b|\bVloume\b', 'Volume', text, flags=re.I)
    return text


def section_heading(text):
    """Readable semibold heading used consistently in settings inspectors."""
    label = QLabel(text)
    font = label.font()
    font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)
    label.setStyleSheet('font-weight: 600; color: #f5f4ff; padding-top: 6px; padding-bottom: 2px; font-size: 12px;')
    return label


DOCK_CARD_INSET = 8


def space_dock_card(dock):
    """Let Qt position the dock; inset title and body *equally* instead.

    QDockWidget lays out a custom title bar separately from its content. A
    margin on the dock itself can therefore inset only one of them on some
    Qt styles. Keeping dock margins at zero and wrapping the title/body with
    matched margins prevents the visual misalignment without changing docking.
    """
    dock.setContentsMargins(0, 0, 0, 0)
    return dock


def dock_card_title(title):
    """Top inset for a custom title bar; matches the body card horizontally."""
    outer = QWidget()
    outer.setObjectName('DockCardTitleInset')
    layout = QVBoxLayout(outer)
    layout.setContentsMargins(DOCK_CARD_INSET, DOCK_CARD_INSET, DOCK_CARD_INSET, 0)
    layout.setSpacing(0)
    layout.addWidget(title)
    return outer


def dock_card_body(content):
    """Bottom inset for a card body, matching dock_card_title exactly."""
    card = QFrame()
    card.setObjectName('DockCardBody')
    stack = QVBoxLayout(card)
    stack.setContentsMargins(2, 0, 2, 2)
    stack.setSpacing(0)
    stack.addWidget(content)
    outer = QWidget()
    outer.setObjectName('DockCardBodyInset')
    frame_layout = QVBoxLayout(outer)
    frame_layout.setContentsMargins(DOCK_CARD_INSET, 0, DOCK_CARD_INSET, DOCK_CARD_INSET)
    frame_layout.setSpacing(0)
    frame_layout.addWidget(card)
    return outer


def normalized_qt_color(value):
    """UI color notation: RGB when opaque, native-compatible ARGB otherwise."""
    if str(value).strip().lower() == 'transparent':
        return '#00000000'
    color = QColor(value) if isinstance(value, QColor) else QColor(str(value))
    if not color.isValid():
        raise ValueError('Expected #RRGGBB, #AARRGGBB, or transparent')
    return color.name(QColor.HexArgb if color.alpha() < 255 else QColor.HexRgb).upper()


def rounded_swatch_pixmap(source):
    """Round the actual icon pixels, not merely the surrounding button border.

    Qt does not clip a QPushButton's QIcon to its stylesheet border-radius:
    without this mask, rectangular color and gradient samples obscure the
    curved corners. Keep the two-pixel inset and the icon corners transparent.
    """
    clipped = QPixmap(source.size())
    clipped.fill(Qt.transparent)
    painter = QPainter(clipped)
    painter.setRenderHint(QPainter.Antialiasing, True)
    radius = min(4.0, clipped.width() / 4.0, clipped.height() / 4.0)
    outline = QPainterPath()
    outline.addRoundedRect(
        QRectF(0, 0, clipped.width(), clipped.height()), radius, radius)
    painter.setClipPath(outline)
    painter.drawPixmap(0, 0, source)
    painter.end()
    return clipped


def show_color_swatch(button, color_text, object_name):
    """Consistent 34x26 clickable swatch with checkerboard behind alpha."""
    color = QColor(color_text)
    surface = QPixmap(COLOR_SWATCH_WIDTH - 4, COLOR_SWATCH_HEIGHT - 4)
    surface.fill(QColor('#dce2e9'))
    painter = QPainter(surface)
    step = 6
    for y in range(0, surface.height(), step):
        for x in range(0, surface.width(), step):
            if (x // step + y // step) % 2:
                painter.fillRect(x, y, step, step, QColor('#8795a7'))
    painter.fillRect(surface.rect(), color)
    painter.end()
    button.setIcon(QIcon(rounded_swatch_pixmap(surface)))
    button.setIconSize(QSize(COLOR_SWATCH_WIDTH - 4, COLOR_SWATCH_HEIGHT - 4))
    button.setStyleSheet(
        f'QPushButton#{object_name} {{background: #283247; '
        'border: 1px solid #8794a7; border-radius: 6px; '
        'padding: 0px; min-height: 0px;}'
        f'QPushButton#{object_name}:hover {{border: 2px solid #eff8ff;}}')
    button.setToolTip('Transparent' if color.alpha() == 0 else color_text.upper())


def choose_theme_color(initial_color, parent, title, *, allow_transparency=True):
    """Use a deterministic public-widget layout, not Qt private dialog internals.

    Basic colors + eyedropper/transparent come first, numeric HSV/RGB/HTML and
    alpha are below a divider, custom colors below the second divider.
    No separate selected-color sample bars are created anywhere.
    """
    from theme_color_dialog import ThemeColorDialog
    initial = QColor(initial_color)
    picker = ThemeColorDialog(initial, parent, title,
                              allow_transparency=allow_transparency)
    if sys.platform == 'win32':
        QTimer.singleShot(0, lambda: request_dark_windows_titlebar(picker))
    if picker.exec() == QDialog.DialogCode.Accepted:
        return picker.selectedColor()
    return QColor()


def accent_icon(glyph, color='#e8f9ff', rounded_square=False):
    """Draw simple vector-style UI icons; no external assets or icon fonts."""
    pix = QPixmap(21, 21)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    if rounded_square:
        painter.setBrush(QColor(color))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(1, 1, 19, 19), 5, 5)
        ink = QColor('#121b28')
    else:
        ink = QColor(color)
    font = QFont('Segoe UI Symbol' if glyph in '☼♪' else 'Segoe UI')
    font.setPixelSize(14 if rounded_square else 18)
    font.setWeight(QFont.Weight.DemiBold)
    painter.setFont(font)
    painter.setPen(QPen(ink))
    painter.drawText(QRectF(0, 0, 21, 21), Qt.AlignCenter, glyph)
    painter.end()
    return QIcon(pix)


def editor_icon(key, color='#d8f6ff', fallback='*'):
    """Consistent Material icon; simple offline fallback before dependency setup."""
    icon = material_icon(key, color=color)
    if icon is not None and not icon.isNull():
        return icon
    return accent_icon(fallback, color)


def pixmap_from_base64(value):
    if not value: return QPixmap()
    try:
        data = base64.b64decode(value, validate=True)
        pix = QPixmap()
        return pix if pix.loadFromData(data) else QPixmap()
    except (ValueError, TypeError):
        return QPixmap()


def encode_png_image(path):
    from PIL import Image
    img = Image.open(path).convert('RGBA')
    out = io.BytesIO()
    img.save(out, format='PNG', optimize=True)
    return base64.b64encode(out.getvalue()).decode('ascii')



class ToolboxDockTitle(QFrame):
    """Comfortably sized browser title aligned with the Components strip.

    Never force a 35px title: Windows DPI scaling can crop the label.
    """

    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        self.setObjectName('WidgetBrowserTitle')
        self.setMinimumHeight(33)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 3, 8, 3)
        layout.setSpacing(7)
        icon = QLabel(self)
        icon.setObjectName('WidgetBrowserTitleIcon')
        icon.setFixedSize(19, 20)
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(editor_icon('widget_browser', '#b9ece2', '◇').pixmap(17, 17))
        icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(icon)
        title = QLabel('Widgets', self)
        title.setObjectName('WidgetBrowserTitleLabel')
        title.setMinimumHeight(21)
        title.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(title, 1)
        self.availability_button = QToolButton(self)
        self.availability_button.setObjectName('WidgetAvailabilityFilter')
        self.availability_button.setIcon(editor_icon('filter', '#e4e6f4', '≡'))
        self.availability_button.setIconSize(QSize(16, 16))
        self.availability_button.setFixedSize(22, 22)
        self.availability_button.setCheckable(True)
        self.availability_button.setToolTip('Show only widgets with an available native type')
        layout.addWidget(self.availability_button)
        dock_control = QToolButton(self)
        dock_control.setObjectName('WidgetBrowserDockButton')
        dock_control.setIcon(editor_icon('dock', '#a8a4c0', '▢'))
        dock_control.setIconSize(QSize(14, 14))
        dock_control.setFixedSize(21, 21)
        dock_control.setToolTip('Float or dock the widget browser')
        dock_control.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
        layout.addWidget(dock_control)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width(), max(33, hint.height(), self.fontMetrics().height() + 11))

    def mousePressEvent(self, event):
        event.ignore()

    def mouseMoveEvent(self, event):
        event.ignore()

    def mouseDoubleClickEvent(self, event):
        event.ignore()


class InspectorDockTitle(QFrame):
    """DPI-safe dock title with a real icon; leaves native docking behavior intact."""

    def __init__(self, title, icon_key, dock):
        super().__init__(dock)
        self.setObjectName('InspectorDockTitle')
        self.setMinimumHeight(33)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 3, 10, 3)
        row.setSpacing(7)
        icon = QLabel(self)
        icon.setObjectName('InspectorDockTitleIcon')
        icon.setFixedSize(19, 20)
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(editor_icon(icon_key, '#b9ece2', '◇').pixmap(17, 17))
        icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        row.addWidget(icon)
        label = QLabel(title, self)
        label.setObjectName('InspectorDockTitleText')
        label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        label.setMinimumHeight(21)
        label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        row.addWidget(label, 1)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width(), max(33, hint.height(), self.fontMetrics().height() + 11))

    def mousePressEvent(self, event):
        event.ignore()

    def mouseMoveEvent(self, event):
        event.ignore()

    def mouseDoubleClickEvent(self, event):
        event.ignore()


class ToolboxCategoryDelegate(QStyledItemDelegate):
    """Paint screenshot-style cards, without embedding interactive widgets in the tree.

    A QTreeWidgetItem is the *only* owner of expanded state. Since category
    rows are ordinary tree items rather than setItemWidget() overlays, all
    hit-testing and child geometry are handled by Qt's item view.
    """

    def __init__(self, tree):
        super().__init__(tree)
        self.tree = tree

    def paint(self, painter, option, index):
        if index.parent().isValid():
            # Paint the native type choices as real Components-pane icons,
            # enclosed in parentheses. Used native slots get grey icons, while
            # still-available types retain the same color as Components.
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ''
            style = opt.widget.style() if opt.widget else self.tree.style()
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
            descriptors = tuple(index.data(Qt.UserRole + 4) or ())
            native_icon_colors = {
                'text': ('layer_text', '#ffbd6d'),
                'bar': ('layer_bar', '#37ddca'),
                'arc': ('layer_arc', '#b98aff'),
                'image': ('layer_image', '#93dffc'),
                'card': ('layer_image', '#93dffc'),
            }
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            text_color = '#ffffff' if option.state & QStyle.State_Selected else '#e4ebf6'
            if not (index.flags() & Qt.ItemIsEnabled):
                text_color = '#777f90'
            painter.setPen(QColor(text_color))
            label_font = QFont(option.font)
            label_font.setPixelSize(11)
            painter.setFont(label_font)
            rect = QRectF(option.rect)
            text_start = rect.left() + 29
            icon_size = 13
            gap = 3
            indicator_width = 16 + len(descriptors) * (icon_size + gap)
            indicator_start = rect.right() - indicator_width - 3
            label_width = max(6, indicator_start - text_start - 2)
            label = painter.fontMetrics().elidedText(
                str(index.data(Qt.DisplayRole) or ''), Qt.ElideRight, int(label_width))
            painter.drawText(QRectF(text_start, rect.top(), label_width, rect.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, label)
            if descriptors:
                paren_width = 6
                center_y = int(rect.center().y())
                painter.setPen(QColor('#abb6ca'))
                painter.drawText(int(indicator_start), int(center_y + 4), '(')
                icon_x = indicator_start + paren_width
                for kind, available_here in descriptors:
                    icon_id, color = native_icon_colors.get(kind, ('layer_text', '#e3edf8'))
                    if not available_here:
                        color = '#666e7b'
                    icon = editor_icon(icon_id, color, '*')
                    painter.drawPixmap(int(icon_x), int(center_y - icon_size / 2),
                                       icon.pixmap(icon_size, icon_size))
                    icon_x += icon_size + gap
                painter.drawText(int(icon_x), int(center_y + 4), ')')
            painter.restore()
            return

        title = str(index.data(Qt.UserRole) or index.data(Qt.DisplayRole) or '')
        item = self.tree.topLevelItem(index.row())
        expanded = bool(item and item.isExpanded())
        rect = QRectF(option.rect).adjusted(3, 3, -4, -3)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        background = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        background.setColorAt(0, QColor('#303340'))
        background.setColorAt(1, QColor('#252936'))
        painter.setPen(QPen(QColor('#414656'), 1))
        painter.setBrush(QBrush(background))
        painter.drawRoundedRect(rect, 8, 8)

        accent = CATEGORY_ACCENTS.get(title, '#96d4dc')
        icon = item.icon(0) if item else editor_icon('category_' + title, accent)
        icon_size = 22
        icon_x = int(rect.left()) + 10
        icon_y = int(rect.center().y() - icon_size / 2)
        painter.drawPixmap(icon_x, icon_y, icon.pixmap(icon_size, icon_size))

        font = QFont(option.font)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor('#f2f1f8'))
        text_left = rect.left() + 42
        text_right = rect.right() - 33
        painter.drawText(QRectF(text_left, rect.top(), max(4, text_right - text_left), rect.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, title)
        chevron = editor_icon('expand' if expanded else 'collapse', '#eee2ff')
        painter.drawPixmap(int(rect.right() - 24), int(rect.center().y() - 9),
                           chevron.pixmap(18, 18))
        painter.restore()

    def sizeHint(self, option, index):
        if not index.parent().isValid():
            return QSize(1, 44)
        return QSize(1, 30)


class WidgetTree(QTreeWidget):
    """A normal Qt tree with a *single* explicit category click handler.

    No category overlay buttons, no native branch arrows and no competing
    itemClicked handler. Leaf rows keep Qt's regular drag/double-click logic.
    """

    def mousePressEvent(self, event):
        self._pressed_category = None
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.position().toPoint())
            if item is not None and item.parent() is None:
                self._pressed_category = item
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed = getattr(self, '_pressed_category', None)
        self._pressed_category = None
        if pressed is not None:
            item = self.itemAt(event.position().toPoint())
            if event.button() == Qt.LeftButton and item is pressed and pressed.childCount() > 0:
                pressed.setExpanded(not pressed.isExpanded())
                self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None or item.parent() is None:
            return
        sensor = item.data(0, Qt.UserRole)
        if not sensor or not (item.flags() & Qt.ItemIsEnabled):
            return  # category headers and exhausted widgets are not draggable
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, sensor.encode('utf-8'))
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class ComponentList(QListWidget):
    """Components list with separate visibility and geometry-lock controls.

    Both icons are painted into the existing row: no embedded widgets, no
    separate layer records, and no changes to native image/widget serialization.
    """

    delete_requested = Signal()
    visibility_toggle_requested = Signal(str)
    lock_toggle_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pressed_control = None
        self._eye_visible_icon = editor_icon('eye_open', '#c4e5e3', '◉')
        self._eye_hidden_icon = editor_icon('eye_closed', '#8291a3', '◌')
        self._locked_icon = editor_icon('lock_closed', '#ffc28d', '▣')
        self._unlocked_icon = editor_icon('lock_open', '#8291a3', '□')

    def _eye_rect(self, item):
        row = self.visualItemRect(item)
        return QRect(row.right() - 34, row.center().y() - 12, 27, 24)

    def _lock_rect(self, item):
        row = self.visualItemRect(item)
        return QRect(row.right() - 67, row.center().y() - 12, 27, 24)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)
        for index in range(self.count()):
            item = self.item(index)
            row = self.visualItemRect(item)
            if row.isValid() and row.intersects(event.rect()):
                locked = bool(item.data(Qt.UserRole + 2))
                lock_icon = self._locked_icon if locked else self._unlocked_icon
                lock_rect = self._lock_rect(item)
                painter.drawPixmap(lock_rect.center().x() - 10, lock_rect.center().y() - 10,
                                   lock_icon.pixmap(20, 20))
                hidden = bool(item.data(Qt.UserRole + 1))
                eye_icon = self._eye_hidden_icon if hidden else self._eye_visible_icon
                eye_rect = self._eye_rect(item)
                painter.drawPixmap(eye_rect.center().x() - 10, eye_rect.center().y() - 10,
                                   eye_icon.pixmap(20, 20))
        painter.end()

    def mousePressEvent(self, event):
        self._pressed_control = None
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if item is not None:
                for name, rect in (('lock', self._lock_rect(item)),
                                   ('eye', self._eye_rect(item))):
                    if rect.contains(pos):
                        self._pressed_control = (name, str(item.data(Qt.UserRole)))
                        event.accept()
                        return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed = self._pressed_control
        self._pressed_control = None
        if pressed is not None:
            name, key = pressed
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if (event.button() == Qt.LeftButton and item is not None
                    and item.data(Qt.UserRole) == key
                    and (self._lock_rect(item) if name == 'lock' else self._eye_rect(item)).contains(pos)):
                if name == 'lock':
                    self.lock_toggle_requested.emit(key)
                else:
                    self.visibility_toggle_requested.emit(key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and self.currentItem() is not None:
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class CanvasImageItem(QGraphicsPixmapItem):
    """Selectable backdrop/UI picture with a distinct on-canvas selection outline.

    This item references the existing design image field and does not change
    the native image format or the export order.
    """

    def __init__(self, pixmap, role):
        super().__init__(pixmap)
        self.image_role = role
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.setCursor(Qt.PointingHandCursor)

    def paint(self, painter, option, widget=None):
        super().paint(painter, option, widget)
        if self.isSelected() and not WidgetItem._device_capture_active:
            painter.save()
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor('#ff739e'), 1.8, Qt.DashLine))
            painter.drawRect(self.boundingRect().adjusted(0.5, 0.5, -0.5, -0.5))
            painter.restore()


class CompactPropertyStack(QStackedWidget):
    """Size to the active inspector page rather than the largest page."""

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def setCurrentIndex(self, index):
        super().setCurrentIndex(index)
        self.updateGeometry()


class ElidedPathLabel(QLabel):
    """One-line path with middle ellipsis; full path remains in the tooltip."""

    def __init__(self, parent=None):
        super().__init__('', parent)
        self._full_text = ''
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setStyleSheet('color: #a4b7ca;')

    def set_full_text(self, text):
        self._full_text = str(text or '')
        self.setToolTip(self._full_text)
        self._update_elision()

    def _update_elision(self):
        super().setText(self.fontMetrics().elidedText(
            self._full_text, Qt.ElideMiddle, max(10, self.width() - 4)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elision()


class CanvasHintLabel(ElidedPathLabel):
    """Keep the orientation visible when the canvas toolbar is narrow."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet('')  # Use the shared dark-theme CanvasHint rule.

    def _update_elision(self):
        QLabel.setText(self, self.fontMetrics().elidedText(
            self._full_text, Qt.ElideRight, max(10, self.width() - 4)))


class PropertyColorEditor(QWidget):
    """Clickable, fixed-size color swatch plus editable HEX code.

    Both inputs use the same color_changed path, so Arc foreground/background
    and native Text colors update their model and live canvas identically.
    """

    color_changed = Signal(str)

    def __init__(self, value='#ffffff', label='Color', parent=None):
        super().__init__(parent)
        self.color_label = label
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.swatch = QPushButton('', self)
        self.swatch.setObjectName('PropertyColorSwatch')
        self.swatch.setFixedSize(COLOR_SWATCH_WIDTH, COLOR_SWATCH_HEIGHT)
        self.swatch.setCursor(Qt.PointingHandCursor)
        self.swatch.setAccessibleName('Choose ' + label.lower())
        self.swatch.setToolTip('Choose ' + label.lower())
        self.swatch.clicked.connect(self.pick_color)
        row.addWidget(self.swatch)
        self.hex = QLineEdit(self)
        self.hex.setObjectName('PropertyColorHex')
        self.hex.setMaxLength(11)
        self.hex.setPlaceholderText('#RRGGBB / #AARRGGBB')
        self.hex.editingFinished.connect(self.hex_edited)
        row.addWidget(self.hex, 1)
        self._color = '#ffffff'
        self.set_color(value)

    def pick_color(self):
        selected = choose_theme_color(QColor(self._color), self, self.color_label)
        if selected.isValid():
            self.change_color(normalized_qt_color(selected))

    def set_color(self, value):
        try:
            self._color = normalized_qt_color(value)
        except ValueError:
            self._color = '#FFFFFF'
        self.hex.blockSignals(True)
        self.hex.setText(self._color)
        self.hex.blockSignals(False)
        show_color_swatch(self.swatch, self._color, 'PropertyColorSwatch')
        self.swatch.setToolTip(
            'Choose ' + self.color_label.lower() + ' (' + self._color + ')')

    def hex_edited(self):
        proposed = self.hex.text().strip()
        if proposed.lower() == 'transparent' or re.fullmatch(
                r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', proposed):
            self.change_color(proposed)
        else:
            self.set_color(self._color)

    def change_color(self, value):
        normalized = normalized_qt_color(value)
        if normalized != self._color:
            self.set_color(normalized)
            self.color_changed.emit(normalized)
        else:
            self.set_color(self._color)


def property_spin_box(minimum=0, maximum=480):
    """Compact spinbox with explicit, legible up/down chevron artwork."""
    box = QSpinBox()
    box.setRange(minimum, maximum)
    box.setObjectName('PropertySpinBox')
    box.setMinimumWidth(75)
    box.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
    icons = pathlib.Path(__file__).parent / 'assets' / 'ui_icons'
    up = (icons / 'property_spin_up.png').resolve().as_posix()
    down = (icons / 'property_spin_down.png').resolve().as_posix()
    box.setStyleSheet("""
        QSpinBox#PropertySpinBox {
            background: #222635; color: #edf2fb;
            border: 1px solid #57586f; border-radius: 6px;
            padding: 3px 22px 3px 7px; min-height: 23px;
        }
        QSpinBox#PropertySpinBox:hover {border-color: #a38abd;}
        QSpinBox#PropertySpinBox:focus {border-color: #19d2cc;}
        QSpinBox#PropertySpinBox::up-button {
            subcontrol-origin: border; subcontrol-position: top right;
            width: 18px; height: 14px; background: #32364a;
            border: none; border-left: 1px solid #555a70;
            border-top-right-radius: 5px;
        }
        QSpinBox#PropertySpinBox::down-button {
            subcontrol-origin: border; subcontrol-position: bottom right;
            width: 18px; height: 14px; background: #32364a;
            border: none; border-left: 1px solid #555a70;
            border-bottom-right-radius: 5px;
        }
        QSpinBox#PropertySpinBox::up-button:hover,
        QSpinBox#PropertySpinBox::down-button:hover {background: #514266;}
        QSpinBox#PropertySpinBox::up-arrow {
            image: url("{up}"); width: 12px; height: 10px;
        }
        QSpinBox#PropertySpinBox::down-arrow {
            image: url("{down}"); width: 12px; height: 10px;
        }
        QSpinBox#PropertySpinBox:read-only {color: #b7c1d3;}
        QSpinBox#PropertySpinBox:disabled {background: #1b1f2c; color: #738095;}
    """.replace("{up}", up).replace("{down}", down))
    return box


def property_pair(label_a, a, label_b, b):
    """One compact line: name / X 120 / Y 52, like the approved screenshot."""
    frame = QWidget()
    row = QHBoxLayout(frame)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(5)
    first = QLabel(label_a)
    first.setObjectName('PropertyMiniLabel')
    second = QLabel(label_b)
    second.setObjectName('PropertyMiniLabel')
    row.addWidget(first)
    row.addWidget(a, 1)
    row.addSpacing(5)
    row.addWidget(second)
    row.addWidget(b, 1)
    return frame


def property_named_row(label, control):
    frame = QWidget()
    row = QHBoxLayout(frame)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    text = QLabel(label)
    text.setObjectName('PropertyFieldLabel')
    text.setMinimumWidth(82)
    row.addWidget(text)
    row.addWidget(control, 1)
    return frame


def property_grid_layout():
    """The same three-column alignment for every inspector component type.

    Column 0 identifies a field; columns 1 and 2 have equal stretch so all
    Width/Height and X/Y controls align even when the component type changes.
    """
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(5)
    grid.setColumnMinimumWidth(0, 79)
    grid.setColumnStretch(0, 0)
    grid.setColumnStretch(1, 1)
    grid.setColumnStretch(2, 1)
    return grid


def property_grid_label(text):
    label = QLabel(text)
    label.setObjectName('PropertyGridLabel')
    label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return label


def property_grid_page():
    page = QWidget()
    page.setObjectName('PropertyGridPage')
    return page, property_grid_layout()


class CanvasResizeGrip(QGraphicsObject):
    """Constant-screen-size corner grip attached to a selected widget.

    This is a separate child graphics item so it stays clickable even on a
    native Bar that is thinner than the handle. No extra/native theme element
    is created, and the grip is suppressed in device-preview captures.
    """

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setCursor(Qt.SizeFDiagCursor)
        self.setZValue(1000)
        self.setToolTip('Drag to resize. Text adjusts Font Size; arcs stay circular.')
        self._start_scene_pos = None
        self._initial_properties = None
        self._initial_bounds = (1.0, 1.0)
        self._changed = False
        self.setVisible(False)
        self.reposition()

    def boundingRect(self):
        return QRectF(-6, -6, 12, 12)

    def paint(self, painter, option, widget=None):
        if (WidgetItem._device_capture_active or not self.owner.isSelected()
                or self.owner.data.get('locked', False)):
            return
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor('#1b2636'))
        painter.setPen(QPen(QColor('#ff8faf'), 1.4))
        painter.drawRoundedRect(self.boundingRect().adjusted(0.7, 0.7, -0.7, -0.7), 3, 3)
        painter.setPen(QPen(QColor('#f6f1ff'), 1.25))
        painter.drawLine(QPointF(-1.5, 3.0), QPointF(3.0, -1.5))
        painter.drawLine(QPointF(1.0, 3.0), QPointF(3.0, 1.0))

    def reposition(self):
        rect = self.owner.boundingRect()
        right, bottom = rect.right(), rect.bottom()
        clip = self.owner.parentItem()
        if isinstance(clip, QGraphicsRectItem):
            # Keep the grip usable when a long text or other widget extends
            # beyond the native screen. The content itself remains clipped.
            screen = clip.rect()
            right = min(right, screen.right() - self.owner.pos().x() - 7)
            bottom = min(bottom, screen.bottom() - self.owner.pos().y() - 7)
        self.setPos(QPointF(max(rect.left(), right), max(rect.top(), bottom)))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.owner.data.get('locked', False):
            event.ignore()
            return
        # Clicking the grip selects its parent, never a separate layer.
        self.owner.activated.emit(self.owner.key)
        self.owner.setSelected(True)
        self._start_scene_pos = QPointF(event.scenePos())
        self._initial_properties = dict(self.owner.data)
        rect = self.owner.boundingRect()
        self._initial_bounds = (max(1.0, rect.width()), max(1.0, rect.height()))
        self._changed = False
        event.accept()

    def mouseMoveEvent(self, event):
        if self._start_scene_pos is None or self.owner.data.get('locked', False):
            event.ignore()
            return
        delta = event.scenePos() - self._start_scene_pos
        kind = self.owner.data['kind']
        updated = resized_properties(
            kind, self._initial_properties, delta.x(), delta.y(), self._initial_bounds
        )
        if updated and any(self.owner.data.get(field) != value for field, value in updated.items()):
            self.owner.apply_resize_properties(updated)
            self.owner.resized.emit(self.owner.key)
            self._changed = True
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._start_scene_pos is None:
            event.ignore()
            return
        self.mouseMoveEvent(event)  # Apply a final position even without a last move event.
        self._start_scene_pos = None
        self._initial_properties = None
        if self._changed:
            self.owner.resize_finished.emit(self.owner.key)
        event.accept()


class WidgetItem(QGraphicsObject):
    # The native archR field is a diameter; preview uses half as the radius.
    arc_preview_scale = PREVIEW_RADIUS_RATIO
    _device_capture_active = False  # Hide selection decorations while capturing.
    # The original application controls bar paint globally. Never serialize
    # these preview choices into individual native StatuBar objects.
    app_bar_style = {
        'front_mode':'color', 'front_color':'#24c8ed', 'front_bitmap':'',
        'back_mode':'color', 'back_color':'#000000', 'back_bitmap':''
    }
    moved = Signal(str, int, int)
    activated = Signal(str)
    resized = Signal(str)
    resize_finished = Signal(str)

    def __init__(self, key, data, parent=None, preview_samples=None):
        super().__init__(parent)
        self.key = key
        self.data = data
        self.preview_samples = preview_samples if preview_samples is not None else SAMPLES
        self.native_preview_defaults = {}
        self.setFlags(self.GraphicsItemFlag.ItemIsMovable | self.GraphicsItemFlag.ItemIsSelectable |
                      self.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.OpenHandCursor)
        self.setZValue(common_image_scene_z(data.get('z_index', 10))
                       if data.get('kind') in ('image', 'card', 'static_text') else data.get('z_index', 10))
        self._native_long_cache = None
        self._static_text_cache = None
        self._size = self._preferred_size()
        self.setPos(data['x'], data['y'])
        self.resize_grip = CanvasResizeGrip(self)
        self.set_geometry_locked(bool(data.get('locked', False)))

    def set_geometry_locked(self, locked):
        """Prevent accidental canvas movement/resizing; keep selection active."""
        self.setFlag(self.GraphicsItemFlag.ItemIsMovable, not locked)
        self.setCursor(Qt.ArrowCursor if locked else Qt.OpenHandCursor)
        if hasattr(self, 'resize_grip'):
            self.resize_grip.setAcceptedMouseButtons(Qt.NoButton if locked else Qt.LeftButton)
            self.resize_grip.setVisible(self.isSelected() and not locked)

    def _effective_data(self):
        effective = {**self.native_preview_defaults, **self.data}
        # Short metric text is drawn using native W/H, not font_size alone.
        # New JSON themes may have an explicit size without W/H (older Studio
        # saved this combination, so the preview appeared unchanged). Infer
        # only when size differs from the native template, and never override
        # explicit W/H supplied by an imported .data theme.
        if self.data.get('kind') == 'text' and 'font_size' in self.data:
            widget_name = self.key.split(':', 1)[1]
            if not native_text_is_long(widget_name, effective):
                default_size = self.native_preview_defaults.get('font_size')
                if default_size is not None and int(effective['font_size']) != int(default_size):
                    width, height = native_short_glyph_size(effective['font_size'])
                    if 'native_glyph_width' not in self.data:
                        effective['native_glyph_width'] = width
                    if 'native_glyph_height' not in self.data:
                        effective['native_glyph_height'] = height
        return effective

    def _static_pixmap(self):
        """One cached bitmap for both preview geometry and native export."""
        cache_key = (self.data.get('text'), self.data.get('font_size', 18),
                     self.data.get('font_spacing', 0), self.data.get('color', '#FFFFFF'))
        if self._static_text_cache is None or self._static_text_cache[0] != cache_key:
            image = render_static_text(self.data)
            buffer = io.BytesIO()
            image.save(buffer, 'PNG')
            pixmap = QPixmap()
            pixmap.loadFromData(buffer.getvalue(), 'PNG')
            self._static_text_cache = (cache_key, pixmap)
        return self._static_text_cache[1]

    def _preview_text(self, name, effective):
        # Date/Time normally follow the computer's clock. An explicitly chosen
        # local sample is allowed for layout tests, without changing .data.
        if name in ('Date', 'Time') and self.preview_samples.get(name) is not None:
            return str(self.preview_samples[name])
        return widget_preview_text(name, effective, self.preview_samples)

    def _preferred_size(self):
        kind, name = self.key.split(':', 1)
        if kind == 'static_text':
            pix = self._static_pixmap()
            return (max(1, pix.width()), max(1, pix.height()))
        if kind in ('image', 'card'): return (self.data.get('width', 120), self.data.get('height', 80))
        if kind == 'bar': return (self.data.get('width', 150), self.data.get('height', 13))
        if kind == 'arc':
            return (2 * max(1, round(self.data.get('radius',85) * self.arc_preview_scale)), 2 * max(1,round(self.data.get('radius',85) * self.arc_preview_scale)))
        effective=self._effective_data()
        text=self._preview_text(name, effective)
        if native_text_is_long(name, effective):
            bitmap = self._native_long_bitmap(text, effective)
            if bitmap is not None:
                _image, (_left, _top, right, bottom) = bitmap
                return (max(1, right), max(1, bottom))
            font = self._long_qt_font(effective)
            ink = QFontMetricsF(font).tightBoundingRect(text)
            ink_x, ink_y = native_text_ink_offset(name, effective)
            return (max(1, int(ink_x + ink.width() + .999)),
                    max(1, int(ink_y + ink.height() + .999)))
        metrics=native_text_layout(text,effective)
        ink_x, ink_y = native_text_ink_offset(name, effective)
        # Network values are painted inside a 0.00-width field and right-aligned
        # in it; the selection bounds must cover that complete field too.
        right_inset = network_preview_right_inset(name, text, effective)
        # At compact font size 14, glyph edge antialiasing can extend by a
        # fraction of a pixel beyond the tight computed ink rectangle. Give
        # Qt a 2px right/bottom safety margin so the preview/selection bounds
        # do not clip it. No glyph, position or native-export setting changes.
        padding = 2 if int(effective.get('font_size', 18)) == 14 else 0
        return (max(1, ink_x + right_inset + metrics['width'] + padding),
                max(1, ink_y + metrics['height'] + padding))

    def boundingRect(self):
        if self.data.get('kind') == 'arc':
            return QRectF(*arc_bounds(max(1, round(self.data.get('radius',85) * self.arc_preview_scale)), self.data.get('stroke',7)))
        return QRectF(0, 0, *self._size)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        kind, name = self.key.split(':', 1)
        rect = self.boundingRect()
        if self.isSelected() and not self._device_capture_active:
            painter.setBrush(QColor(223, 81, 132, 66))
            painter.setPen(QPen(QColor('#ff739e'), 1.5, Qt.DashLine))
            painter.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), 4, 4)
        elif kind == 'text':
            painter.setPen(Qt.NoPen)
        effective=self._effective_data()
        accent=QColor(effective.get('color','#ffffff' if kind in ('text','custom','static_text') else '#38bdf8'))
        if kind == 'card':
            width = max(1, int(self.data.get('width', 120)))
            height = max(1, int(self.data.get('height', 80)))
            radius = min(width / 2, height / 2, max(0, int(self.data.get('border_radius', 12))))
            stroke = min(width / 2, height / 2, max(0, int(self.data.get('border_width', 1))))
            background = QColor(self.data.get('background_color', '#243447'))
            outline = QColor(self.data.get('border_color', '#6A91BD'))
            painter.setBrush(QBrush(background))
            if stroke and outline.alpha():
                painter.setPen(QPen(outline, stroke))
                inset = stroke / 2
                painter.drawRoundedRect(rect.adjusted(inset, inset, -inset, -inset),
                                        max(0, radius - inset), max(0, radius - inset))
            else:
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(rect, radius, radius)
            if self.isSelected() and not self._device_capture_active:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor('#ff739e'), 1.5, Qt.DashLine))
                painter.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), radius, radius)
        elif kind == 'static_text':
            pix = self._static_pixmap()
            if not pix.isNull():
                painter.drawPixmap(rect.toRect(), pix, pix.rect())
        elif kind == 'image':
            pix = pixmap_from_base64(self.data.get('image_data'))
            if not pix.isNull():
                painter.drawPixmap(rect.toRect(), pix, pix.rect())
            else:
                painter.setPen(QColor('#94a3b8'))
                painter.drawText(rect, Qt.AlignCenter, 'Select image…')
        elif kind in ('custom','text','static_text') and accent.alpha() > 0:
            self._draw_native_style_text(painter,rect,self._preview_text(name,effective),accent,name)
        elif kind == 'bar':
            # Global application-level bar rendering, NEVER theme widget color.
            # The stock theme stores bar geometry; actual fill is driven by
            # stock application settings and (optionally) statusbar BMP assets.
            style = self.app_bar_style
            painter.setPen(Qt.NoPen)
            def paint_fill(prefix, area):
                file = style.get(prefix+'_bitmap', '')
                if style.get(prefix+'_mode') == 'bitmap' and file:
                    bmp = QPixmap(file)
                    if not bmp.isNull():
                        painter.drawPixmap(area.toRect(), bmp, bmp.rect())
                        return
                painter.fillRect(area, QColor(style.get(prefix+'_color','#000000')))
            paint_fill('back', rect)
            paint_fill('front', QRectF(rect.x(),rect.y(),rect.width()*.42,rect.height()))
        elif kind == 'arc':
            stroke=max(1,float(self.data.get('stroke',7)))
            # Native arc bounds are a preview approximation. New native exports
            # regenerate the cached XY ring pixels when geometry changes.
            arc=rect.adjusted(stroke/2,stroke/2,-stroke/2,-stroke/2)
            painter.setBrush(Qt.NoBrush)
            back=QColor(self.data.get('back_color','#000000'))
            subdivided = bool(self.data.get('subsection', False))
            if back.alpha():
                # Subdivision belongs to the foreground only. Keep the
                # background track smooth and continuous in either mode.
                painter.setPen(QPen(back, stroke))
                painter.drawArc(arc, 0, 360*16)
            if accent.alpha():
                front_pen = QPen(accent, stroke)
                if subdivided:
                    front_pen.setCapStyle(Qt.FlatCap)
                painter.setPen(front_pen)
                start, span = arc_draw_start(self.data), arc_draw_span(self.data)
                if subdivided:
                    # Sample 25% fill, approximately two visible subdivisions.
                    # Preview only: native useInternal and pixel cache untouched.
                    divisions = max(1, round(abs(span) / 45.0))
                    for segment_start, segment_span in arc_subdivision_segments(
                            start, span, divisions, 4.0):
                        painter.drawArc(arc, round(segment_start*16), round(segment_span*16))
                else:
                    painter.drawArc(arc,round(start*16),round(span*16))

    @staticmethod
    def _long_qt_font(data):
        """Natural text shaping for the Windows-GDI+-unavailable fallback."""
        font = QFont(STOCK_FONT_FAMILY or 'Consolas')
        font.setPixelSize(max(1, int(data.get('font_size', 18))))
        font.setBold(True)
        font.setStyleStrategy(QFont.PreferAntialias)
        return font

    def _native_long_bitmap(self, value, data):
        """Cache a native GDI+ image; keep its actual ink bounds, not canvas-wide padding.

        GDI+ DrawString already adds the native left/top bearing. Never apply
        the preview-only ink offset twice or alter the native .data spacing.
        """
        key = (str(value), int(data.get('font_size', 18)),
               QColor(data.get('color', '#ffffff')).name())
        if self._native_long_cache is not None and self._native_long_cache[0] == key:
            return self._native_long_cache[1]
        raster = raster_long_text(*key)
        if raster is None:
            self._native_long_cache = (key, None)
            return None
        width, height, pixels = raster
        bounds = raster_ink_bounds(raster)
        if bounds[2] == 0 or bounds[3] == 0:
            # Some GDI+/font configurations can return success but no ink.
            # Never render an apparently missing text widget in that case.
            self._native_long_cache = (key, None)
            return None
        # copy() detaches the image from the Python byte buffer; GDI+ keeps
        # that buffer only in its own bounded pixel cache.
        image = QImage(pixels, width, height, width * 4, QImage.Format_ARGB32).copy()
        result = (image, bounds)
        self._native_long_cache = (key, result)
        return result

    def _draw_native_style_text(self,painter,rect,value,color,widget_name=''):
        """Native long strings use GDI+ whole-string rendering on Windows.

        The old per-glyph reference-'8' stretch and punctuation-specific
        advances produce artificial gaps between characters. For long-string
        elements we now draw one shaped string (native GDI+, or Qt fallback).
        Existing calibrated short-string drawing is deliberately untouched.
        """
        value = str(value)
        effective = self._effective_data()
        if native_text_is_long(widget_name, effective):
            bitmap = self._native_long_bitmap(value, effective)
            if bitmap is not None:
                image, (_left, _top, right, bottom) = bitmap
                if right > 0 and bottom > 0:
                    source = QRectF(0, 0, right, bottom)
                    painter.drawImage(QRectF(rect.x(), rect.y(), right, bottom), image, source)
                return
            # The stock executable/font may be absent, or GDI+ unavailable.
            # Render the *whole string* with Qt shaping and normal font
            # fallback, never custom advances or punctuation exceptions.
            font = self._long_qt_font(effective)
            ink = QFontMetricsF(font).tightBoundingRect(value)
            visual_x, visual_y = native_text_ink_offset(widget_name, effective)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QPointF(rect.x() + visual_x - ink.left(),
                                     rect.y() + visual_y - ink.top()), value)
            return
        metrics = native_text_layout(value, effective)
        visual_x, visual_y = native_text_ink_offset(widget_name, effective)
        # Native numeric network text reserves a 0.00-width field. Short
        # samples move inward from the left so the right edge remains fixed.
        visual_x += network_preview_right_inset(widget_name, value, effective)
        advance = metrics['advance']
        target_w, target_h = metrics['glyph_width'], metrics['glyph_height']
        primary = STOCK_FONT_FAMILY or 'Consolas'
        fallback = STOCK_FALLBACK_FAMILY or 'Segoe UI'
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)

        # All characters share the same reference baseline and height, instead
        # of individually aligning punctuation to the top of its bounding box.
        cache = {}
        pen_x = 0.0
        for idx, char in enumerate(value):
            if char.isspace():
                pen_x += advance * 0.55
                continue
            family = preview_glyph_family(char, primary, fallback)
            if family not in cache:
                font = QFont(family)
                font.setPixelSize(100)
                font.setStyleStrategy(QFont.PreferAntialias)
                reference = QPainterPath()
                reference.addText(0, 0, font, '8')
                bbox = reference.boundingRect()
                if bbox.width() <= 0 or bbox.height() <= 0:
                    continue
                cache[family] = (font, bbox, target_w / bbox.width(), target_h / bbox.height())
            if family not in cache:
                continue
            font, reference_bounds, sx, sy = cache[family]
            glyph = QPainterPath()
            glyph.addText(0, 0, font, char)
            if glyph.isEmpty():
                continue
            painter.save()
            painter.translate(rect.x() + visual_x + pen_x, rect.y() + visual_y)
            painter.scale(sx, sy)
            # Same upper-left origin and baseline used for '8'; descenders and
            # punctuation retain their natural locations relative to digits.
            painter.translate(-reference_bounds.left(), -reference_bounds.top())
            painter.drawPath(glyph)
            painter.restore()
            # Native font spacing is a full-cell advance for digits/letters.
            # Preserve a partial cell for punctuation, with breathing room
            # after narrow glyphs. The v0.22 0.20-0.65 advance was too tight.
            if char in '.,:;!|':
                ink_ratio = glyph.boundingRect().width() / reference_bounds.width()
                pen_x += advance * max(0.68, min(0.85, ink_ratio + 0.34))
            elif char in '/\\':
                pen_x += advance * 0.82
            else:
                pen_x += advance

    def apply_resize_properties(self, updated):
        """Change native-backed geometry before Qt recalculates its scene index."""
        if (self.data.get('kind') == 'text' and 'font_size' in updated
                and int(updated['font_size']) != int(self._effective_data().get('font_size', 18))
                and not native_text_is_long(self.key.split(':', 1)[1], self._effective_data())):
            # Grip resize must make the same W/H updates as Properties edits.
            width, height = native_short_glyph_size(updated['font_size'])
            updated = {**updated, 'native_glyph_width': width,
                       'native_glyph_height': height}
        if self.data.get('kind') == 'image' and self.data.get('icon_pack_name'):
            width = int(updated.get('width', self.data.get('width', 28)))
            height = int(updated.get('height', self.data.get('height', 28)))
            if (width, height) != (self.data.get('width', 28), self.data.get('height', 28)):
                try:
                    updated = {**updated, 'image_data': icon_png_base64(
                        self.data['icon_pack_name'], self.data.get('color', '#A5DD6E'),
                        width, height)}
                except (ValueError, OSError):
                    # If the icon library is temporarily missing, the stored
                    # PNG still scales like any other Common Image.
                    pass
        self.prepareGeometryChange()
        self.data.update(updated)
        self._native_long_cache = None
        self._static_text_cache = None
        self._size = self._preferred_size()
        self.resize_grip.reposition()
        self.update()

    def refresh_style(self):
        self._native_long_cache = None
        self._static_text_cache = None
        self.prepareGeometryChange()
        self._size=self._preferred_size()
        if hasattr(self, 'resize_grip'):
            self.resize_grip.reposition()
        self.update()

    def itemChange(self, change, value):
        if change == self.GraphicsItemChange.ItemSelectedHasChanged and hasattr(self, 'resize_grip'):
            if value:
                self.resize_grip.reposition()
            self.resize_grip.setVisible(bool(value) and not self.data.get('locked', False))
        if change == self.GraphicsItemChange.ItemPositionChange and self.scene():
            if self.data.get('locked', False):
                return self.pos()
            pos = value
            bounds = self.scene().sceneRect()
            x = max(0, min(int(round(pos.x())), int(bounds.width()) - 1))
            y = max(0, min(int(round(pos.y())), int(bounds.height()) - 1))
            return QPointF(x, y)
        if change == self.GraphicsItemChange.ItemPositionHasChanged and self.scene():
            self.moved.emit(self.key, round(self.pos().x()), round(self.pos().y()))
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        self.activated.emit(self.key)
        if not self.data.get('locked', False):
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.setCursor(Qt.ArrowCursor if self.data.get('locked', False) else Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)


class CanvasView(QGraphicsView):
    drop_widget = Signal(str, int, int)
    zoom_changed = Signal(float)
    delete_requested = Signal()
    nudge_requested = Signal(int, int)
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setAcceptDrops(True)
        self.setRenderHint(QPainter.Antialiasing)
        checker = QPixmap(24, 24)
        checker.fill(QColor('#171b29'))
        checker_painter = QPainter(checker)
        checker_painter.fillRect(0, 0, 12, 12, QColor('#1b2030'))
        checker_painter.fillRect(12, 12, 12, 12, QColor('#1b2030'))
        checker_painter.end()
        self.checker_brush = QBrush(checker)
        self.setBackgroundBrush(self.checker_brush)
        self.setDragMode(self.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(self.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setStyleSheet('border: 0;')

    def keyPressEvent(self, event):
        # Keyboard nudging is canvas-local. Property spin boxes and text inputs
        # retain their normal Left/Right/Up/Down editing behavior.
        arrows = {
            Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
            Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1),
        }
        if (event.key() in arrows
                and not (event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))
                and any(isinstance(item, WidgetItem) for item in self.scene().selectedItems())):
            dx, dy = arrows[event.key()]
            step = 10 if event.modifiers() & Qt.ShiftModifier else 1
            self.nudge_requested.emit(dx * step, dy * step)
            event.accept()
            return
        # Only the focused canvas handles Delete. Text/property editors retain
        # the usual Delete-key behavior for editing their own content.
        if event.key() == Qt.Key_Delete and self.scene().selectedItems():
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME): event.acceptProposedAction()
        else: super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME): event.acceptProposedAction()
        else: super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasFormat(MIME):
            key = bytes(event.mimeData().data(MIME)).decode('utf-8')
            p = self.mapToScene(event.position().toPoint())
            self.drop_widget.emit(key, round(p.x()), round(p.y()))
            event.acceptProposedAction()
        else: super().dropEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier and event.angleDelta().y():
            direction = 1 if event.angleDelta().y() > 0 else -1
            current = self.transform().m11()
            target = stepped_zoom(current, direction)
            if target != current:
                self.scale(target / current, target / current)
            self.zoom_changed.emit(self.transform().m11())
            event.accept()
        else:
            super().wheelEvent(event)


class Studio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'Turing Theme Studio - v{STUDIO_VERSION}')
        self.setWindowIcon(editor_icon('app', '#19ccc8', 'O'))
        self._brand_logo_label = None
        self.resize(1450, 900)
        self.project_path = None
        self.native_theme_path = None
        self._clean_snapshot = None
        self._device_preview_dialog = None
        self.design = None
        self.items = {}
        self.common_serial = 0
        self.current_key = None
        self.selected_image_role = None
        self.image_items_by_role = {}
        self._hidden_components = set()  # Workspace-only; never saved or exported.
        self.is_loading = False
        self.stock_font_path = None
        self.application_preferences = QSettings('TuringThemeStudio', 'ThemeStudio')
        # Preview samples are local preferences, never part of a theme.
        # None means live clock for Date/Time; other metrics use stock samples.
        self.preview_samples = dict(SAMPLES)
        for name in ('Date', 'Time'):
            self.preview_samples[name] = None
        for name in SAMPLES:
            key = 'preview/value/' + name
            if self.application_preferences.contains(key):
                preference = self.application_preferences.value(key, '', type=str)
            elif name in ('InternetUp', 'InternetDown'):
                # Preserve the settings users made in v0.45.43.
                preference = self.application_preferences.value(
                    'preview/network/' + name, '', type=str)
            else:
                preference = ''
            if (preference and (name not in ('InternetUp', 'InternetDown')
                                or valid_network_preview_sample(preference))):
                self.preview_samples[name] = preference
        saved_theme_dir = self.application_preferences.value('paths/themes_directory', '', type=str)
        self.themes_directory = (pathlib.Path(saved_theme_dir) if saved_theme_dir and pathlib.Path(saved_theme_dir).is_dir() else None)
        saved_app_config = self.application_preferences.value('paths/app_config', '', type=str)
        default_app_config = find_stock_config()
        self.stock_config_path = (pathlib.Path(saved_app_config) if saved_app_config and pathlib.Path(saved_app_config).is_file()
                                  else default_app_config)
        self.bar_style = {
            name: self.application_preferences.value('bar/'+name, default, type=str)
            for name,default in WidgetItem.app_bar_style.items()
        }
        WidgetItem.app_bar_style = self.bar_style
        self.stock_gradients = stock_gradient_files(self.stock_config_path)
        stock_exe = find_stock_executable()
        if stock_exe:
            try:
                register_stock_font(stock_exe)
                self.stock_font_path = str(stock_exe)
                # Native GDI+ whole-string glyph advances match the stock
                # editor more closely than per-glyph Qt drawing for long text.
                # Failures automatically fall back to Qt's shaped text path.
                register_native_gdi_plus(str(stock_exe))
            except (OSError, ValueError):
                pass  # The editor remains usable with its fallback renderer.
        self._init_ui()
        self.new_project('portrait')
        # Snapshot comparisons catch every edit source, including drag, color,
        # image changes, duplication and JSON-only properties.
        self._dirty_indicator_timer = QTimer(self)
        self._dirty_indicator_timer.timeout.connect(self._refresh_dirty_indicator)
        self._dirty_indicator_timer.start(700)

    def _init_ui(self):
        self.scene = QGraphicsScene(self)
        self.view = CanvasView(self.scene)
        self.view.drop_widget.connect(self.add_widget)
        self.view.zoom_changed.connect(self.update_zoom_label)
        self.view.delete_requested.connect(self.remove_selected)
        self.view.nudge_requested.connect(self.nudge_selected)
        self.view.setToolTip('Select a canvas widget, then use Arrow keys to move 1 px or Shift+Arrow for 10 px.')
        self.scene.selectionChanged.connect(self.selection_changed)

        # Cyber Aurora workbench: the canvas is above the Components strip.
        # All elements in this layout are real editor controls, not mock controls.
        central = QWidget()
        central.setObjectName('Workbench')
        workbench_layout = QVBoxLayout(central)
        workbench_layout.setContentsMargins(11, 10, 11, 10)
        workbench_layout.setSpacing(9)
        self.workbench_split = QSplitter(Qt.Vertical)
        self.workbench_split.setObjectName('WorkbenchSplitter')
        self.workbench_split.setChildrenCollapsible(False)
        self.workbench_split.setHandleWidth(7)

        canvas_panel = QFrame()
        canvas_panel.setObjectName('CanvasPanel')
        canvas_column = QVBoxLayout(canvas_panel)
        canvas_column.setContentsMargins(0, 0, 0, 0)
        canvas_column.setSpacing(0)
        canvas_panel.setMinimumHeight(285)

        document_bar = QFrame()
        document_bar.setObjectName('DocumentBar')
        document_row = QHBoxLayout(document_bar)
        document_row.setContentsMargins(13, 7, 13, 7)
        document_row.setSpacing(9)
        self.document_icon = QLabel()
        self.document_icon.setObjectName('DocumentThemeIcon')
        self.document_icon.setFixedSize(21, 21)
        self.document_icon.setAlignment(Qt.AlignCenter)
        self.document_icon.setPixmap(editor_icon('document_theme', '#ffabc4', '□').pixmap(18, 18))
        document_row.addWidget(self.document_icon)
        self.document_chip = QLabel('Untitled Theme')
        self.document_chip.setObjectName('DocumentChip')
        self.document_chip.setMaximumWidth(390)
        self.document_chip.setToolTip('Current theme or design name')
        document_row.addWidget(self.document_chip)
        document_row.addStretch(1)
        view_caption = QLabel('VISUAL EDITOR  /  NATIVE .DATA')
        view_caption.setObjectName('DocumentCaption')
        document_row.addWidget(view_caption)
        canvas_column.addWidget(document_bar)

        canvas_actions = QFrame()
        canvas_actions.setObjectName('CanvasActions')
        actions_row = QHBoxLayout(canvas_actions)
        actions_row.setContentsMargins(11, 7, 11, 7)
        actions_row.setSpacing(7)
        # Selection/movement stays enabled by default via CanvasView.
        # Zoom/Fit remains available in the main toolbar (A2).
        info_icon = QLabel()
        info_icon.setObjectName('CanvasInfoIcon')
        info_icon.setFixedSize(16, 17)
        info_icon.setAlignment(Qt.AlignCenter)
        info_icon.setPixmap(editor_icon('info', '#c4a07b', 'i').pixmap(15, 15))
        actions_row.addWidget(info_icon)
        self.canvas_note = CanvasHintLabel()
        self.canvas_note.setObjectName('CanvasHint')
        self.canvas_note.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.canvas_note.setWordWrap(False)
        self.canvas_note.setMinimumWidth(0)
        self.canvas_note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        actions_row.addWidget(self.canvas_note, 1)
        self.delete_canvas_button = QPushButton('Delete')
        self.delete_canvas_button.setObjectName('DeleteSelectedButton')
        self.delete_canvas_button.setIcon(editor_icon('workspace_delete', '#ffbad0', 'x'))
        self.delete_canvas_button.setToolTip('Remove the selected widget or image (Delete key when the canvas has focus)')
        self.delete_canvas_button.clicked.connect(self.remove_selected)
        actions_row.addWidget(self.delete_canvas_button)
        self.clear_all_button = QPushButton('Clear All')
        self.clear_all_button.setObjectName('ClearAllButton')
        self.clear_all_button.setIcon(editor_icon('workspace_clear', '#ffc19e', 'x'))
        self.clear_all_button.setToolTip('Remove every component and image from the current canvas')
        self.clear_all_button.clicked.connect(self.clear_all_canvas)
        actions_row.addWidget(self.clear_all_button)
        canvas_column.addWidget(canvas_actions)

        canvas_view_frame = QFrame()
        canvas_view_frame.setObjectName('CanvasViewFrame')
        canvas_frame_layout = QVBoxLayout(canvas_view_frame)
        # Reserve a full rounded-corner gutter below the checkerboard viewport.
        canvas_frame_layout.setContentsMargins(8, 8, 8, 12)
        canvas_frame_layout.addWidget(self.view)
        canvas_column.addWidget(canvas_view_frame, 1)

        self.workbench_split.addWidget(canvas_panel)

        components_panel = QFrame()
        components_panel.setObjectName('ComponentsPanel')
        components_panel.setMinimumHeight(145)
        components_layout = QVBoxLayout(components_panel)
        components_layout.setContentsMargins(0, 0, 0, 0)
        components_layout.setSpacing(0)
        components_header = QFrame()
        components_header.setObjectName('ComponentsHeader')
        components_header.setMinimumHeight(33)
        header_row = QHBoxLayout(components_header)
        header_row.setContentsMargins(10, 3, 10, 3)
        header_row.setSpacing(7)
        components_icon = QLabel()
        components_icon.setObjectName('ComponentsHeaderIcon')
        components_icon.setFixedSize(19, 20)
        components_icon.setAlignment(Qt.AlignCenter)
        components_icon.setPixmap(editor_icon('widget_browser', '#b9ece2', '◇').pixmap(17, 17))
        header_row.addWidget(components_icon)
        components_title = QLabel('Components')
        components_title.setObjectName('ComponentsTitle')
        components_title.setMinimumHeight(21)
        components_title.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        header_row.addWidget(components_title)
        header_row.addStretch(1)
        self.components_counter = QLabel('0 on canvas')
        self.components_counter.setObjectName('ComponentsCounter')
        header_row.addWidget(self.components_counter)
        components_layout.addWidget(components_header)
        self.components_list_holder = QVBoxLayout()
        self.components_list_holder.setContentsMargins(9, 7, 9, 9)
        components_layout.addLayout(self.components_list_holder, 1)
        self.workbench_split.addWidget(components_panel)
        self.workbench_split.setStretchFactor(0, 5)
        self.workbench_split.setStretchFactor(1, 2)
        self.workbench_split.setSizes([565, 190])
        workbench_layout.addWidget(self.workbench_split, 1)
        self.setCentralWidget(central)

        # Tree headers remain visible and categories can be expanded/collapsed.
        self.toolbox = WidgetTree()
        self.toolbox.setObjectName('WidgetCatalog')
        self.toolbox.setIconSize(QSize(19, 19))
        self.toolbox.setFrameShape(QFrame.NoFrame)
        self.toolbox.setHeaderHidden(True)
        self.toolbox.setRootIsDecorated(False)
        self.toolbox.setItemsExpandable(True)  # Normal model expansion is required
        self.toolbox.setIndentation(23)
        self.toolbox.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.toolbox.setExpandsOnDoubleClick(False)
        self.toolbox.setDragEnabled(True)
        self.toolbox.setSelectionMode(QAbstractItemView.SingleSelection)
        self.toolbox.setAnimated(False)  # Deterministic hit-testing after expand/collapse
        self.toolbox.setItemDelegate(ToolboxCategoryDelegate(self.toolbox))
        # Only WidgetTree.mouseReleaseEvent toggles category rows.
        self.toolbox.itemExpanded.connect(self._sync_toolbox_category_arrow)
        self.toolbox.itemCollapsed.connect(self._sync_toolbox_category_arrow)
        self.toolbox.itemDoubleClicked.connect(self.toolbox_item_activated)
        left = QDockWidget('Widgets', self)
        space_dock_card(left)
        self.widgets_dock = left
        left.setObjectName('WidgetsDock')
        left.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)  # No close button
        self.toolbox_title = ToolboxDockTitle(left)
        left.setTitleBarWidget(dock_card_title(self.toolbox_title))
        self.widget_availability_filter = self.toolbox_title.availability_button
        self.widget_availability_filter.toggled.connect(lambda _: self._filter_toolbox())
        toolbox_container = QWidget()
        toolbox_container.setObjectName('ToolboxContainer')
        toolbox_layout = QVBoxLayout(toolbox_container)
        toolbox_layout.setContentsMargins(8, 8, 8, 9)
        toolbox_layout.setSpacing(7)
        toolbox_layout.addWidget(self.toolbox, 1)
        left.setWidget(dock_card_body(toolbox_container))
        left.setMinimumWidth(245)
        self.addDockWidget(Qt.LeftDockWidgetArea, left)

        self.layers = ComponentList()
        self.layers.currentItemChanged.connect(self.layer_clicked)
        self.layers.delete_requested.connect(self.remove_selected)
        self.layers.visibility_toggle_requested.connect(self.toggle_component_visibility)
        self.layers.lock_toggle_requested.connect(self.toggle_component_lock)
        self.layers.setObjectName('ComponentsList')
        self.layers.setSpacing(3)
        self.components_list_holder.addWidget(self.layers)
        # One consistent three-column inspector grid for every component type.
        # The underlying native widget values and change handlers are unchanged.
        right = QFrame()
        right.setObjectName('PropertiesCard')
        layout = QVBoxLayout(right)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(0)
        properties_grid = property_grid_layout()
        layout.addLayout(properties_grid)

        self.kind_label = QLabel('No component selected')
        self.kind_label.setObjectName('PropertyNameValue')
        self.kind_label.setMinimumHeight(29)
        self.kind_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        properties_grid.addWidget(property_grid_label('Name'), 0, 0)
        properties_grid.addWidget(self.kind_label, 0, 1, 1, 2)

        self.type_combo = QComboBox()
        self.type_combo.setObjectName('PropertyTypeCombo')
        self.type_combo.currentIndexChanged.connect(self.visual_type_changed)
        properties_grid.addWidget(property_grid_label('Type'), 1, 0)
        properties_grid.addWidget(self.type_combo, 1, 1, 1, 2)

        # One preview-only value per native metric Text. User Defined has its
        # own real Text property and is intentionally not duplicated here.
        self.preview_value_label = property_grid_label('Preview Value')
        self.preview_value_edit = QLineEdit()
        self.preview_value_edit.setObjectName('PropertyPreviewValue')
        self.preview_value_edit.setMaxLength(48)
        self.preview_value_edit.setToolTip(
            'Sample value for this Text metric in the canvas and Preview. '
            'Local preference only: does not modify JSON, native .data, or sensor readings. '
            'Clear the field to restore its default sample (or the live clock for Date/Time).')
        self.preview_value_edit.editingFinished.connect(self.metric_preview_value_changed)
        self.preview_value_reset = QPushButton('Reset')
        self.preview_value_reset.setObjectName('PropertyPreviewValueReset')
        self.preview_value_reset.setToolTip("Restore this metric's normal preview value.")
        self.preview_value_reset.clicked.connect(self.metric_preview_value_reset)
        properties_grid.addWidget(self.preview_value_label, 2, 0)
        properties_grid.addWidget(self.preview_value_edit, 2, 1)
        properties_grid.addWidget(self.preview_value_reset, 2, 2)

        self.properties_stack = CompactPropertyStack()
        self.properties_stack.setObjectName('PropertiesTypeStack')
        properties_grid.addWidget(self.properties_stack, 3, 0, 1, 3)

        text_frame, text_grid = property_grid_page()
        text_frame.setLayout(text_grid)
        self.font_spin = property_spin_box(8, 80)  # Static Text supports arbitrary sizes.
        self.font_spin.setPrefix('Size  ')
        self.font_spin.setToolTip('Static Text size (bitmap-rendered).')
        self.font_spin.valueChanged.connect(self.style_edited)
        self.native_font_combo = QComboBox()
        self.native_font_combo.setObjectName('PropertyTypeCombo')
        self.native_font_combo.setToolTip(
            'Native Text: original presets 18, 24, 30, 40; Studio also offers compact 14 '
            '(estimated glyph W/H, verify on native hardware). Existing nonstandard sizes are preserved.')
        for native_size in EDITOR_FONT_SIZES:
            self.native_font_combo.addItem(str(native_size), native_size)
        self.native_font_combo.currentIndexChanged.connect(self.style_edited)
        self.font_input_stack = QStackedWidget()
        self.font_input_stack.addWidget(self.native_font_combo)
        self.font_input_stack.addWidget(self.font_spin)
        self.spacing_spin = property_spin_box(0, 200)
        self.spacing_spin.setPrefix('Space  ')
        self.spacing_spin.setToolTip('Font Spacing')
        self.spacing_spin.valueChanged.connect(self.style_edited)
        text_grid.addWidget(property_grid_label('Font'), 0, 0)
        text_grid.addWidget(self.font_input_stack, 0, 1)
        text_grid.addWidget(self.spacing_spin, 0, 2)
        self.text_color = PropertyColorEditor('#ffffff', label='Font Color')
        self.text_color.color_changed.connect(lambda value: self.properties_color_changed('text', value))
        text_grid.addWidget(property_grid_label('Font Color'), 1, 0)
        text_grid.addWidget(self.text_color, 1, 1, 1, 2)
        self.custom_text_label = property_grid_label('Text')
        self.custom_text_edit = QLineEdit()
        self.custom_text_edit.textEdited.connect(self.custom_text_changed)
        text_grid.addWidget(self.custom_text_label, 2, 0)
        text_grid.addWidget(self.custom_text_edit, 2, 1, 1, 2)
        self.static_z_label = property_grid_label('Z-Index')
        self.static_z_spin = property_spin_box(-999, 999)
        self.static_z_spin.valueChanged.connect(self.z_edited)
        text_grid.addWidget(self.static_z_label, 3, 0)
        text_grid.addWidget(self.static_z_spin, 3, 1, 1, 2)
        self.properties_stack.addWidget(text_frame)

        # Bar foreground/background belong to Application Settings globally,
        # never to a particular Bar component's Properties panel.
        bar_frame, bar_grid = property_grid_page()
        bar_frame.setLayout(bar_grid)
        self.properties_stack.addWidget(bar_frame)

        arc_frame, arc_grid = property_grid_page()
        arc_frame.setLayout(arc_grid)
        self.arc_front_color = PropertyColorEditor('#38bdf8', label='Arc Foreground Color')
        self.arc_back_color = PropertyColorEditor('#000000', label='Arc Background Color')
        self.arc_front_color.color_changed.connect(lambda value: self.properties_color_changed('arc_front', value))
        self.arc_back_color.color_changed.connect(lambda value: self.properties_color_changed('arc_back', value))
        arc_grid.addWidget(property_grid_label('Foreground'), 0, 0)
        arc_grid.addWidget(self.arc_front_color, 0, 1, 1, 2)
        arc_grid.addWidget(property_grid_label('Background'), 1, 0)
        arc_grid.addWidget(self.arc_back_color, 1, 1, 1, 2)
        self.arc_start = property_spin_box(0, 100)
        self.arc_start.setPrefix('')
        self.arc_start.setToolTip("Foreground starting angle, 0-100% clockwise from middle-right (3 o\'clock). 0 and 100 are equivalent; does not control fill length.")
        self.arc_start.valueChanged.connect(self.arc_edited)
        self.arc_subsection = QCheckBox('Subdivision')
        self.arc_subsection.toggled.connect(self.arc_edited)
        arc_grid.addWidget(property_grid_label('Start %'), 2, 0)
        arc_grid.addWidget(self.arc_start, 2, 1)
        arc_grid.addWidget(self.arc_subsection, 2, 2)
        self.arc_stroke = property_spin_box(1, 64)
        self.arc_stroke.valueChanged.connect(self.arc_stroke_edited)
        self.arc_stroke.setToolTip('Arc ring thickness; the native arc is always circular.')
        arc_grid.addWidget(property_grid_label('Stroke'), 3, 0)
        arc_grid.addWidget(self.arc_stroke, 3, 1, 1, 2)
        self.properties_stack.addWidget(arc_frame)

        image_frame, image_grid = property_grid_page()
        image_frame.setLayout(image_grid)
        self.image_pick = QPushButton('Choose Image…')
        self.image_pick.clicked.connect(self.pick_widget_image)
        self.image_property_title = property_grid_label('Image')
        image_grid.addWidget(self.image_property_title, 0, 0)
        image_grid.addWidget(self.image_pick, 0, 1, 1, 2)
        # Icon is an editable semantic subtype of the existing Common Image.
        # It stays a normal image record for the established native osdImg bake.
        self.icon_color_label = property_grid_label('Icon Color')
        self.icon_color = PropertyColorEditor('#A5DD6E', label='Icon Color')
        self.icon_color.color_changed.connect(
            lambda value: self.properties_color_changed('icon_color', value))
        image_grid.addWidget(self.icon_color_label, 1, 0)
        image_grid.addWidget(self.icon_color, 1, 1, 1, 2)
        self.z_spin = property_spin_box(-999, 999)
        self.z_spin.valueChanged.connect(self.z_edited)
        image_grid.addWidget(property_grid_label('Z-Index'), 2, 0)
        image_grid.addWidget(self.z_spin, 2, 1, 1, 2)
        self.properties_stack.addWidget(image_frame)

        card_frame, card_grid = property_grid_page()
        card_frame.setLayout(card_grid)
        self.card_background = PropertyColorEditor('#243447', label='Card Background Color')
        self.card_border = PropertyColorEditor('#6A91BD', label='Card Border Color')
        self.card_background.color_changed.connect(lambda value: self.properties_color_changed('card_background', value))
        self.card_border.color_changed.connect(lambda value: self.properties_color_changed('card_border', value))
        card_grid.addWidget(property_grid_label('Background'), 0, 0)
        card_grid.addWidget(self.card_background, 0, 1, 1, 2)
        card_grid.addWidget(property_grid_label('Border Color'), 1, 0)
        card_grid.addWidget(self.card_border, 1, 1, 1, 2)
        self.card_border_width = property_spin_box(0, 100)
        self.card_border_radius = property_spin_box(0, 240)
        self.card_border_width.valueChanged.connect(self.card_style_edited)
        self.card_border_radius.valueChanged.connect(self.card_style_edited)
        card_grid.addWidget(property_grid_label('Border Width'), 2, 0)
        card_grid.addWidget(self.card_border_width, 2, 1, 1, 2)
        card_grid.addWidget(property_grid_label('Corner Radius'), 3, 0)
        card_grid.addWidget(self.card_border_radius, 3, 1, 1, 2)
        self.card_z_spin = property_spin_box(-999, 999)
        self.card_z_spin.valueChanged.connect(self.z_edited)
        card_grid.addWidget(property_grid_label('Z-Index'), 4, 0)
        card_grid.addWidget(self.card_z_spin, 4, 1, 1, 2)
        self.properties_stack.addWidget(card_frame)

        self.size_a = property_spin_box(1, 480)
        self.size_b = property_spin_box(1, 480)
        self.size_a.setPrefix('W  ')
        self.size_b.setPrefix('H  ')
        self.size_a.valueChanged.connect(self.geometry_edited)
        self.size_b.valueChanged.connect(self.geometry_edited)
        self.size_title = property_grid_label('Size')
        properties_grid.addWidget(self.size_title, 4, 0)
        properties_grid.addWidget(self.size_a, 4, 1)
        properties_grid.addWidget(self.size_b, 4, 2)

        self.x_spin = property_spin_box(0, 479)
        self.y_spin = property_spin_box(0, 479)
        self.x_spin.setPrefix('X  ')
        self.y_spin.setPrefix('Y  ')
        self.x_spin.valueChanged.connect(self.position_edited)
        self.y_spin.valueChanged.connect(self.position_edited)
        properties_grid.addWidget(property_grid_label('Position'), 5, 0)
        properties_grid.addWidget(self.x_spin, 5, 1)
        properties_grid.addWidget(self.y_spin, 5, 2)

        self.native_date_form_widget = QWidget()
        date_grid = property_grid_layout()
        self.native_date_form_widget.setLayout(date_grid)
        self.native_date_title = property_grid_label('Date Offset')
        date_grid.addWidget(self.native_date_title, 0, 0)
        self.native_date_dx_spin = property_spin_box(-20, 20)
        self.native_date_dy_spin = property_spin_box(-20, 20)
        self.native_date_dx_spin.setPrefix('X  ')
        self.native_date_dy_spin.setPrefix('Y  ')
        self.native_date_dx_spin.valueChanged.connect(self.native_date_alignment_changed)
        self.native_date_dy_spin.valueChanged.connect(self.native_date_alignment_changed)
        date_grid.addWidget(self.native_date_dx_spin, 0, 1)
        date_grid.addWidget(self.native_date_dy_spin, 0, 2)
        properties_grid.addWidget(self.native_date_form_widget, 6, 0, 1, 3)
        self.duplicate_button = QPushButton('Duplicate')
        self.duplicate_button.setObjectName('DuplicateComponentButton')
        self.duplicate_button.setIcon(editor_icon('duplicate', '#b8f5e8', '□'))
        self.duplicate_button.setToolTip('Create an identical component with a new identity and the same position')
        self.duplicate_button.clicked.connect(self.duplicate_selected)
        layout.addStretch(1)
        # Keep Duplicate visibly separated from the final Properties controls.
        layout.addSpacing(16)
        layout.addWidget(self.duplicate_button)

        dock_right = QDockWidget('Properties', self)
        space_dock_card(dock_right)
        self.properties_dock = dock_right
        dock_right.setObjectName('PropertiesDock')
        dock_right.setTitleBarWidget(dock_card_title(InspectorDockTitle('Properties', 'properties', dock_right)))
        dock_right.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        inspector_scroll = QScrollArea()
        inspector_scroll.setObjectName('PropertiesScroll')
        inspector_scroll.setWidgetResizable(True)
        inspector_scroll.setFrameShape(QScrollArea.NoFrame)
        inspector_scroll.setWidget(right)
        dock_right.setWidget(dock_card_body(inspector_scroll))
        dock_right.setMinimumWidth(318)
        self.addDockWidget(Qt.RightDockWidgetArea, dock_right)

        # Components are hosted below the canvas, as in the approved design.

        # Theme Settings are separate from widget properties and the toolbox.
        settings_widget = QWidget()
        settings_layout = QVBoxLayout(settings_widget)
        settings_layout.setContentsMargins(10, 7, 10, 8)
        settings_layout.setSpacing(5)
        settings_layout.addWidget(section_heading('Orientation'))
        self.orientation_combo = QComboBox()
        self.orientation_combo.addItem('Portrait (320 × 480)', 'portrait')
        self.orientation_combo.addItem('Landscape (480 × 320)', 'landscape')
        self.orientation_combo.setToolTip(
            'Orientation can be changed only while the canvas is empty. '
            'Adding a component or UI/background image locks orientation.')
        self.orientation_combo.currentIndexChanged.connect(self.orientation_changed)
        settings_layout.addWidget(self.orientation_combo)

        # Match the Background reset button's size and right edge to the
        # UI Image and Background Image remove buttons underneath it.
        # The hex field takes the remaining width and shrinks as needed.
        theme_remove_button_size = QSize(32, 27)
        background_row = QHBoxLayout()
        background_row.setContentsMargins(0, 3, 0, 2)
        background_row.setSpacing(6)
        background_row.addWidget(property_grid_label('Background'))
        self.bg_button = QPushButton('')
        self.bg_button.setObjectName('ThemeBackgroundSwatch')
        self.bg_button.setFixedSize(COLOR_SWATCH_WIDTH, COLOR_SWATCH_HEIGHT)
        self.bg_button.setToolTip('Choose background color')
        self.bg_button.clicked.connect(self.pick_background)
        background_row.addWidget(self.bg_button)
        self.bg_color_hex = QLineEdit()
        self.bg_color_hex.setObjectName('ThemeBackgroundHex')
        self.bg_color_hex.setMaxLength(7)
        self.bg_color_hex.setMinimumWidth(65)
        self.bg_color_hex.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.bg_color_hex.setPlaceholderText('#RRGGBB')
        self.bg_color_hex.setToolTip('Background color HEX code')
        self.bg_color_hex.editingFinished.connect(self.background_color_code_changed)
        background_row.addWidget(self.bg_color_hex, 1)
        self.clear_background_color_button = QPushButton('×')
        self.clear_background_color_button.setObjectName('ThemeBackgroundReset')
        self.clear_background_color_button.setFixedSize(theme_remove_button_size)
        self.clear_background_color_button.setToolTip('Reset background color to default')
        self.clear_background_color_button.clicked.connect(self.reset_background_color)
        background_row.addWidget(self.clear_background_color_button)
        settings_layout.addLayout(background_row)

        # UI bitmap is above the background bitmap, matching preview layer order.
        ui_image_row = QHBoxLayout()
        self.ui_image_button = QPushButton('UI Image')
        self.ui_image_button.clicked.connect(self.pick_ui_image)
        ui_image_row.addWidget(self.ui_image_button, 1)
        self.clear_ui_image_button = QPushButton('×')
        self.clear_ui_image_button.setToolTip('Remove UI Image')
        self.clear_ui_image_button.setFixedSize(theme_remove_button_size)
        self.clear_ui_image_button.clicked.connect(self.clear_ui_image)
        ui_image_row.addWidget(self.clear_ui_image_button)
        settings_layout.addLayout(ui_image_row)

        bg_image_row = QHBoxLayout()
        self.bg_image_button = QPushButton('Background Image')
        self.bg_image_button.clicked.connect(self.pick_background_image)
        bg_image_row.addWidget(self.bg_image_button, 1)
        self.clear_bg_image_button = QPushButton('×')
        self.clear_bg_image_button.setToolTip('Remove Background Image')
        self.clear_bg_image_button.setFixedSize(theme_remove_button_size)
        self.clear_bg_image_button.clicked.connect(self.clear_background_image)
        bg_image_row.addWidget(self.clear_bg_image_button)
        settings_layout.addLayout(bg_image_row)
        settings_layout.addWidget(section_heading('Preview Composition'))
        self.native_image_mode = QComboBox()
        self.native_image_mode.addItems(['UI', 'Background', 'UI & Background'])
        self.native_image_mode.setCurrentIndex(2)
        self.native_image_mode.setToolTip('Choose visible bitmap layers. This setting changes the preview only.')
        self.native_image_mode.currentIndexChanged.connect(lambda _: self.refresh_all())
        settings_layout.addWidget(self.native_image_mode)
        settings_layout.addWidget(section_heading('UI Image Orientation (Preview)'))
        self.ui_image_orientation = QComboBox()
        # Explicit preview-only rotation choices.
        for degrees in (0, 90, 180):
            self.ui_image_orientation.addItem(f'{degrees}°', degrees)
        self.ui_image_orientation.setToolTip(
            'Rotate the UI bitmap in the editor preview only. '
            'This does not change the stored bitmap or native .data export.'
        )
        self.ui_image_orientation.currentIndexChanged.connect(lambda _: self.refresh_all())
        settings_layout.addWidget(self.ui_image_orientation)
        # Per-metric sample values now live directly below Type in Properties;
        # do not provide a second, conflicting editor in Theme Settings.
        settings_layout.addStretch(1)
        settings_dock = QDockWidget('Theme Settings', self)
        space_dock_card(settings_dock)
        self.theme_settings_dock = settings_dock
        settings_dock.setObjectName('ThemeSettingsDock')
        settings_dock.setTitleBarWidget(dock_card_title(InspectorDockTitle('Theme Settings', 'theme_settings', settings_dock)))
        settings_dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)  # No close button
        settings_scroll = QScrollArea()
        settings_scroll.setObjectName('ThemeSettingsScroll')
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QScrollArea.NoFrame)
        settings_scroll.setWidget(settings_widget)
        settings_dock.setWidget(dock_card_body(settings_scroll))
        settings_dock.setMinimumWidth(245)
        self.addDockWidget(Qt.LeftDockWidgetArea, settings_dock)
        self.splitDockWidget(self.widgets_dock, settings_dock, Qt.Vertical)
        # App settings affect rendering but are NOT serialized in .data themes.
        app_widget = QWidget()
        app_layout = QVBoxLayout(app_widget)
        app_layout.setContentsMargins(10, 7, 10, 8)
        app_layout.setSpacing(5)
        app_layout.addWidget(section_heading('Bar Color Settings'))
        self.bar_style_controls = {}
        self.bar_style_widgets = {}
        self.stock_gradient_pickers = {}
        for prefix, caption in (('front', 'Foreground'), ('back', 'Background')):
            app_layout.addWidget(section_heading(caption))
            mode = QComboBox()
            mode.addItem('Color', 'color')
            mode.addItem('Gradient (BMP)', 'bitmap')
            mode.setCurrentIndex(max(0, mode.findData(self.bar_style[prefix + '_mode'])))
            mode.currentIndexChanged.connect(lambda _index, p=prefix: self.bar_style_changed(p))
            app_layout.addWidget(mode)  # Across all three columns.

            color_row = QWidget()
            color_grid = QGridLayout(color_row)
            color_grid.setContentsMargins(0, 2, 0, 0)
            color_grid.setHorizontalSpacing(8)
            color_grid.addWidget(property_grid_label('Color'), 0, 0)
            color_swatch = QPushButton('')
            color_swatch.setObjectName('BarColorSwatch')
            color_swatch.setFixedSize(COLOR_SWATCH_WIDTH, COLOR_SWATCH_HEIGHT)
            color_swatch.setCursor(Qt.PointingHandCursor)
            color_swatch.setToolTip(f'Choose {caption.lower()} bar color')
            color_swatch.setAccessibleName(f'Choose {caption.lower()} bar color')
            color_swatch.clicked.connect(lambda _checked=False, p=prefix: self.pick_bar_color(p))
            color_grid.addWidget(color_swatch, 0, 1)
            color_hex = QLineEdit()
            color_hex.setObjectName('BarColorHex')
            color_hex.setMaxLength(11)
            color_hex.setPlaceholderText('#RRGGBB / #AARRGGBB')
            color_hex.editingFinished.connect(lambda p=prefix: self.bar_color_code_changed(p))
            color_grid.addWidget(color_hex, 0, 2)
            color_grid.setColumnStretch(0, 0)
            color_grid.setColumnStretch(1, 0)
            color_grid.setColumnStretch(2, 1)
            app_layout.addWidget(color_row)

            gradient_row = QWidget()
            gradient_grid = QGridLayout(gradient_row)
            gradient_grid.setContentsMargins(0, 2, 0, 0)
            gradient_grid.setHorizontalSpacing(8)
            gradient_grid.addWidget(property_grid_label('Gradient'), 0, 0)
            gradient_preview = QPushButton('')
            gradient_preview.setObjectName('BarGradientSwatch')
            gradient_preview.setFixedSize(COLOR_SWATCH_WIDTH, COLOR_SWATCH_HEIGHT)
            gradient_preview.setCursor(Qt.PointingHandCursor)
            gradient_preview.setToolTip('Choose a BMP gradient image')
            gradient_preview.setAccessibleName('Choose a BMP gradient image')
            gradient_preview.setStyleSheet(
                'QPushButton#BarGradientSwatch {'
                'background: #222635; border: 1px solid #8794a7;'
                'border-radius: 6px; padding: 0px; min-height: 0px; }'
                'QPushButton#BarGradientSwatch:hover {'
                'border: 2px solid #eff8ff; }')
            gradient_preview.clicked.connect(lambda _checked=False, p=prefix: self.choose_bar_style(p))
            gradient_grid.addWidget(gradient_preview, 0, 1)
            choose = QPushButton('Browse BMP')
            choose.setToolTip('Select a BMP gradient image')
            choose.clicked.connect(lambda _checked=False, p=prefix: self.choose_bar_style(p))
            gradient_grid.addWidget(choose, 0, 2)
            gradient_grid.setColumnStretch(0, 0)
            gradient_grid.setColumnStretch(1, 0)
            gradient_grid.setColumnStretch(2, 1)
            app_layout.addWidget(gradient_row)

            stock_picker = QComboBox()
            stock_picker.setToolTip('Original stock gradients from config/statusbar')
            stock_picker.addItem('Select Stock Gradient…', '')
            for title, bitmap_path in self.stock_gradients.items():
                stock_picker.addItem(title, bitmap_path)
            active_bitmap = self.bar_style.get(prefix + '_bitmap', '')
            if active_bitmap:
                for index in range(1, stock_picker.count()):
                    if pathlib.Path(stock_picker.itemData(index)) == pathlib.Path(active_bitmap):
                        stock_picker.setCurrentIndex(index)
                        break
            stock_picker.setEnabled(bool(self.stock_gradients))
            stock_picker.currentIndexChanged.connect(
                lambda _index, p=prefix: self.stock_gradient_selected(p))
            app_layout.addWidget(stock_picker)
            current = ElidedPathLabel()
            current.setObjectName('BarGradientPath')
            app_layout.addWidget(current)
            self.bar_style_controls[prefix] = (mode, choose, current)
            self.stock_gradient_pickers[prefix] = stock_picker
            self.bar_style_widgets[prefix] = {
                'color_row': color_row, 'gradient_row': gradient_row,
                'color_swatch': color_swatch, 'color_hex': color_hex,
                'gradient_preview': gradient_preview,
            }
            self.update_bar_style_labels(prefix)
        if not self.stock_gradients:
            note = QLabel('Stock gradients unavailable; Browse BMP is still available.')
            note.setWordWrap(True)
            app_layout.addWidget(note)
        # Brightness is a STOCK APPLICATION / DEVICE setting, not a theme field.
        # Do not silently transmit USB commands or mutate the installed config.
        app_layout.addWidget(section_heading('Brightness (Preview Only)'))
        brightness_row = QHBoxLayout()
        self.brightness_slider = QSlider(Qt.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setValue(100)
        self.brightness_slider.setToolTip('Adjusts the preview image only; does not change screen hardware brightness.')
        self.brightness_label = QLabel('100%')
        self.brightness_label.setFixedWidth(40)
        self.brightness_slider.valueChanged.connect(self.update_brightness_preview)
        brightness_row.addWidget(self.brightness_slider, 1)
        brightness_row.addWidget(self.brightness_label)
        app_layout.addLayout(brightness_row)
        # Path selectors are preferences only. No AppConfig.data bytes are edited.
        app_layout.addSpacing(5)
        app_layout.addWidget(section_heading('File Locations'))
        self.theme_dir_button = QPushButton('Select Themes Directory…')
        self.theme_dir_button.clicked.connect(self.select_themes_directory)
        app_layout.addWidget(self.theme_dir_button)
        self.theme_dir_label = ElidedPathLabel()
        self.theme_dir_label.setStyleSheet('color: #a4b7ca;')
        app_layout.addWidget(self.theme_dir_label)
        self.config_path_button = QPushButton('Select App Configuration…')
        self.config_path_button.clicked.connect(self.select_app_configuration)
        app_layout.addWidget(self.config_path_button)
        self.config_path_label = ElidedPathLabel()
        self.config_path_label.setStyleSheet('color: #a4b7ca;')
        app_layout.addWidget(self.config_path_label)
        self.update_path_labels()
        app_layout.addStretch(1)
        app_dock = QDockWidget('Application Settings', self)
        space_dock_card(app_dock)
        self.application_settings_dock = app_dock
        app_dock.setObjectName('ApplicationSettingsDock')
        app_dock.setTitleBarWidget(dock_card_title(InspectorDockTitle('Application Settings', 'application_settings', app_dock)))
        app_dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        app_scroll = QScrollArea()
        app_scroll.setObjectName('ApplicationSettingsScroll')
        app_scroll.setWidgetResizable(True)
        app_scroll.setFrameShape(QScrollArea.NoFrame)
        app_scroll.setWidget(app_widget)
        app_dock.setWidget(dock_card_body(app_scroll))
        app_dock.setMinimumWidth(318)
        self.addDockWidget(Qt.RightDockWidgetArea, app_dock)
        # Right: Properties above Application Settings. Left: Widgets above Theme Settings.
        self.splitDockWidget(dock_right, app_dock, Qt.Vertical)
        self.resizeDocks([dock_right, app_dock], [435, 335], Qt.Vertical)
        self.resizeDocks([self.widgets_dock, settings_dock], [515, 260], Qt.Vertical)
        QTimer.singleShot(0, self._size_initial_panes)

        # Branded strip replaces the mockup's decorative header; the normal
        # Windows title bar remains usable for dragging, resizing and closing.
        brand_bar = QToolBar('Studio Header', self)
        brand_bar.setObjectName('BrandBar')
        brand_bar.setMovable(False)
        brand_bar.setFloatable(False)
        # One centered row avoids the independent QToolBar widget baselines
        # that clipped the title on Windows with display scaling enabled.
        # Use a minimum, not a fixed height: Qt may need extra height at high DPI.
        brand_bar.setMinimumHeight(38)
        brand_contents = QWidget()
        brand_contents.setObjectName('BrandContents')
        brand_contents.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        brand_row = QHBoxLayout(brand_contents)
        brand_row.setContentsMargins(8, 3, 8, 3)
        brand_row.setSpacing(8)
        brand_logo = QLabel()
        brand_logo.setObjectName('BrandLogo')
        brand_logo.setFixedSize(26, 26)
        brand_logo.setAlignment(Qt.AlignCenter)
        self._brand_logo_label = brand_logo
        brand_logo.setPixmap(editor_icon('app', '#36e0d9', 'O').pixmap(24, 24))
        brand_row.addWidget(brand_logo, 0, Qt.AlignVCenter)
        brand_name = QLabel('Turing Theme Studio')
        brand_name.setObjectName('BrandName')
        brand_name.setMinimumHeight(26)
        brand_name.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        brand_row.addWidget(brand_name, 0, Qt.AlignVCenter)
        version_chip = QLabel(f'v{STUDIO_VERSION}')
        version_chip.setObjectName('VersionChip')
        version_chip.setMinimumHeight(24)
        version_chip.setAlignment(Qt.AlignCenter)
        brand_row.addWidget(version_chip, 0, Qt.AlignVCenter)
        brand_row.addStretch(1)
        brand_bar.addWidget(brand_contents)
        self.addToolBar(Qt.TopToolBarArea, brand_bar)
        self.addToolBarBreak(Qt.TopToolBarArea)

        tb = QToolBar('Project')
        tb.setObjectName('MainToolbar')
        tb.setMovable(False)
        tb.setIconSize(QSize(26, 26))
        self.addToolBar(tb)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        def action(name, callback, shortcut=None, glyph=None, role=None,
                   icon_key=None, icon_only=False):
            a = QAction(name, self)
            if icon_key or glyph:
                color = '#12242d' if role == 'primary' else '#d8f6ff'
                a.setIcon(editor_icon(icon_key or '', color, glyph or '*'))
            a.triggered.connect(callback)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            tb.addAction(a)
            button = tb.widgetForAction(a)
            if button is not None:
                if role:
                    button.setProperty('uiRole', role)
                if icon_only:
                    button.setToolButtonStyle(Qt.ToolButtonIconOnly)
                    button.setFixedWidth(40)
                    button.setToolTip(name)
                    button.setAccessibleName(name)
            return a
        action('New', self.prompt_new, 'Ctrl+N', '+', role='neutral', icon_key='new')
        tb.addSeparator()
        action('Open .data', self.open_native, 'Ctrl+O', '▱', icon_key='open_data')
        action('Save .data', self.export_native, 'Ctrl+S', '▣', icon_key='save_data')
        tb.addSeparator()
        action('Open .JSON', self.open_project, 'Ctrl+Shift+O', '{', icon_key='open_json')
        action('Save JSON', lambda: self.save_project(as_new=True), 'Ctrl+Shift+S', '▣', icon_key='save_json')
        tb.addSeparator()
        yaml_action = QAction(editor_icon('export_yaml', '#8d97ac', '^'), 'Export .YAML', self)
        yaml_action.setToolTip('YAML export is not available')
        yaml_action.setEnabled(False)
        tb.addAction(yaml_action)
        tb.addSeparator()
        action('Zoom −', lambda: self.zoom_by(-1), glyph='−', icon_key='zoom_out')
        self.zoom_percent = QLabel('100%')
        self.zoom_percent.setAlignment(Qt.AlignCenter)
        self.zoom_percent.setFixedWidth(43)
        self.zoom_percent.setToolTip('Current canvas zoom')
        tb.addWidget(self.zoom_percent)
        action('Zoom +', lambda: self.zoom_by(1), glyph='+', icon_key='zoom_in')
        action('Fit', self.fit_canvas, glyph='□', icon_key='fit')
        tb.addSeparator()
        device_action = action('Preview', self.preview_on_device, glyph='>', role='success', icon_key='preview')
        device_action.setToolTip('Open Theme Preview; optionally send the canvas to a connected screen')
        # Canvas-local controls and the Properties pane handle image/widget removal.
        self.statusBar().showMessage('Ready')
        self.setStyleSheet('''
            /* Cyber Aurora 2 — carefully framed dark UI; native theme data untouched. */
            QMainWindow { background: #10131d; color: #f0eef9; }
            QWidget { color: #edf0f9; font-family: "Segoe UI"; font-size: 13px; }
            QMainWindow::separator { background: #171a28; width: 8px; height: 7px; }
            QMainWindow::separator:hover { background: #5a4070; }
            QWidget#Workbench { background: #11141f; }
            QFrame#CanvasPanel, QFrame#ComponentsPanel {
                background: #171b28; border: 1px solid #3c4056;
                border-radius: 12px;
            }
            QFrame#DocumentBar {
                background: #171922; border: none; border-bottom: 1px solid #34374a;
                border-top-left-radius: 11px; border-top-right-radius: 11px;
            }
            QLabel#DocumentChip {
                background: #4a293e; border: 1px solid #a34a74;
                color: #fff0f8; padding: 6px 9px;
                border-radius: 6px; font-size: 13px; font-weight: 600;
            }
            QLabel#DocumentThemeIcon { background: transparent; border: none; }
            QLabel#DocumentCaption { color: #848a9e; font-size: 10px; font-weight: 600; }
            QFrame#CanvasActions { background: #191c28; border: none; border-bottom: 1px solid #313646; }
            QFrame#CanvasViewFrame {
                background: #181c2a; border: none;
                border-bottom-left-radius: 11px; border-bottom-right-radius: 11px;
            }
            QGraphicsView { background: #171b29; border: none; border-radius: 5px; }
            QLabel#CanvasInfoIcon { background: transparent; border: none; }
            QLabel#CanvasHint {
                background: transparent; border: none;
                color: #c1a083; padding: 0px 2px;
                font-weight: 500; font-size: 10px;
            }
            QSplitter#WorkbenchSplitter::handle { background: #11141f; }
            QSplitter#WorkbenchSplitter::handle:hover { background: #4a395a; }
            QFrame#ComponentsHeader {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b4446,stop:1 #212e37);
                border: none; border-bottom: 1px solid #45696b;
                border-top-left-radius: 11px; border-top-right-radius: 11px;
            }
            QLabel#ComponentsTitle { background: transparent; border: none; color: #f9f1ff; font-weight: 700; font-size: 13px; }
            QLabel#ComponentsHeaderIcon { background: transparent; border: none; }
            QLabel#ComponentsCounter { background: #243b3d; border: 1px solid #477173; border-radius: 9px; color: #c5e1dd; padding: 2px 6px; font-size: 11px; }
            QListWidget#ComponentsList {
                background: #191d2a; border: none; border-radius: 8px;
                color: #edf1fa; alternate-background-color: #222638;
            }
            QListWidget#ComponentsList::item {
                padding: 6px 76px 6px 10px; margin: 2px 2px;
                border-radius: 5px; border: 1px solid transparent;
            }
            QListWidget#ComponentsList::item:selected {
                background: #573046; color: #fff5f9; border: 1px solid #f47eaa;
            }
            QListWidget#ComponentsList::item:hover:!selected { background: #2b2c40; }
            /* Docks keep all Qt drag/resize behavior. QFrame paints each card. */
            QDockWidget {
                color: #f7ecff; font-weight: 600;
                background: #11141f; border: none;
            }
            QFrame#DockCardBody {
                background: #191c29;
                border-left: 1px solid #4d596b;
                border-right: 1px solid #4d596b;
                border-bottom: 1px solid #4d596b;
                border-top: none;
                border-bottom-left-radius: 11px;
                border-bottom-right-radius: 11px;
            }
            QDockWidget::title {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b4446,stop:1 #212e37);
                color: #edf9f7; padding: 4px 10px;
                border-bottom: 1px solid #45696b; text-align: left;
                font-weight: 700; font-size: 13px;
            }
            QFrame#InspectorDockTitle {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b4446,stop:1 #212e37);
                border: 1px solid #4d596b; border-bottom-color: #45696b;
                border-top-left-radius: 11px; border-top-right-radius: 11px;
            }
            QLabel#InspectorDockTitleIcon { background: transparent; border: none; }
            QLabel#InspectorDockTitleText {
                background: transparent; border: none; color: #edf9f7;
                font-weight: 700; font-size: 13px;
            }
            QDockWidget#PropertiesDock,
            QDockWidget#ThemeSettingsDock,
            QDockWidget#ApplicationSettingsDock {
                background: #11141f; border: none;
            }
            QScrollArea#PropertiesScroll { background: #191c29; border: none; }
            QScrollArea#ThemeSettingsScroll,
            QScrollArea#ApplicationSettingsScroll {
                background: #191c29; border: none;
            }
            QFrame#PropertiesCard { background: #191c29; border: none; border-radius: 9px; }
            QLabel#PropertyNameValue {
                background: #222635; border: 1px solid #57586f;
                border-radius: 6px; padding: 5px 8px; color: #f0eef9;
            }
            QLabel#PropertyFieldLabel {font-size: 12px; font-weight: 600; color: #dce2f1;}
            QLabel#PropertyMiniLabel {font-size: 12px; font-weight: 600; color: #dce2f1;}
            QLineEdit#PropertyColorHex {
                background: #242a3b; color: #f5f4ff;
                border: 1px solid #66617b;
                border-radius: 6px; padding: 4px 7px; min-height: 19px;
                selection-background-color: #825a9e;
                selection-color: #ffffff;
            }
            QLabel#PropertyGridLabel {
                color: #dce5f6; font-size: 12px; font-weight: 600;
                background: transparent;
            }
            QComboBox#PropertyTypeCombo {
                background: #242a3b; color: #f6f5ff;
                border: 1px solid #66617b;
                border-radius: 6px; min-height: 22px; padding: 3px 6px;
            }
            QToolButton#PropertyColorPicker {
                background: #2d3346; border: 1px solid #666981;
                border-radius: 6px; padding: 3px;
            }
            QToolButton#PropertyColorPicker:hover { background: #49365f; border-color: #f08fb6; }
            QDockWidget#ThemeSettingsDock QPushButton,
            QDockWidget#ApplicationSettingsDock QPushButton {
                padding: 3px 7px; min-height: 19px;
            }
            QDockWidget#ThemeSettingsDock QComboBox,
            QDockWidget#ApplicationSettingsDock QComboBox {
                padding: 3px 6px; min-height: 20px;
            }
            QDockWidget#ThemeSettingsDock QLineEdit,
            QDockWidget#ApplicationSettingsDock QLineEdit {
                padding: 3px 6px; min-height: 19px;
            }
            QLineEdit#ThemeBackgroundHex {
                background: #222635; color: #f3f5fc;
                border: 1px solid #64677b; border-radius: 6px;
                padding: 3px 5px; min-height: 19px;
                selection-background-color: #825a9e;
            }
            QLineEdit#ThemeBackgroundHex:focus { border-color: #23c7bb; }
            QDockWidget#ThemeSettingsDock QPushButton#ThemeBackgroundSwatch {
                padding: 0px; min-height: 0px;
            }
            QPushButton#BarGradientSwatch {
                background: #222635; color: #f5f4ff;
                border: 1px solid #8794a7; border-radius: 6px;
                padding: 0px; min-height: 0px;
            }
            QPushButton#BarGradientSwatch:hover {border: 2px solid #eff8ff;}
            QScrollArea { background: #191c29; border: none; }
            QScrollArea > QWidget > QWidget { background: #191c29; }
            /* Screenshot-matched left Components browser; all other panes retain their styles. */
            QDockWidget#WidgetsDock { background: #11141f; border: none; }
            QDockWidget#WidgetsDock QFrame#DockCardBody {
                background: #171922;
                border-color: #4b5364;
            }
            QFrame#WidgetBrowserTitle {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b4446,stop:1 #212e37);
                border: 1px solid #4b5364; border-bottom-color: #45696b;
                border-top-left-radius: 11px; border-top-right-radius: 11px;
            }
            QLabel#WidgetBrowserTitleIcon { background: transparent; border: none; }
            QLabel#WidgetBrowserTitleLabel {
                background: transparent; border: none; font-size: 13px;
                font-weight: 700; color: #edf9f7;
            }
            QToolButton#WidgetBrowserDockButton {
                background: transparent; border: none; border-radius: 4px; padding: 1px;
            }
            QToolButton#WidgetBrowserDockButton:hover { background: #624779; }
            QWidget#ToolboxContainer {
                background: #171922;
                border-bottom-left-radius: 10px;
                border-bottom-right-radius: 10px;
            }
            QTreeWidget#WidgetCatalog {
                background: #171922; border: none; outline: 0px;
                alternate-background-color: #212636;
            }
            QTreeWidget#WidgetCatalog::item {
                background: transparent; color: #e2e5ef; padding: 3px 5px;
                border: 1px solid transparent; border-radius: 6px;
            }
            QTreeWidget#WidgetCatalog::item:selected {
                background: #653448; border-color: #f278a5; color: #fff3fa;
            }
            QTreeWidget#WidgetCatalog::item:hover:!selected { background: transparent; border-color: transparent; }
            QTreeWidget#WidgetCatalog::item:disabled,
            QTreeWidget#WidgetCatalog::item:disabled:hover,
            QTreeWidget#WidgetCatalog::item:disabled:selected {
                background: transparent; border: 1px solid transparent; color: #777e8b;
            }
            QTreeWidget#WidgetCatalog::branch { background: #171922; }
            QLineEdit, QComboBox, QSpinBox {
                background: #222635; color: #edf2fb;
                border: 1px solid #57586f; border-radius: 7px;
                padding: 7px 8px; selection-background-color: #a44c7e;
                min-height: 17px;
            }
            QToolButton#WidgetAvailabilityFilter {
                background: transparent; border: 1px solid transparent;
                border-radius: 6px; padding: 3px;
            }
            QToolButton#WidgetAvailabilityFilter:hover {
                background: #303342; border-color: #5a5b74;
            }
            QToolButton#WidgetAvailabilityFilter:checked {
                background: #58334c; border-color: #e97ca7;
            }
            QComboBox:hover, QLineEdit:hover, QSpinBox:hover { border-color: #af94d4; }
            QComboBox:focus, QLineEdit:focus, QSpinBox:focus { border-color: #19d2cc; }
            QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {
                color: #bac4d7; background: #202432; border-color: #424a60;
            }
            QComboBox::drop-down { border: none; width: 23px; }
            QComboBox::down-arrow {
                image: url("__COMBO_ARROW__"); width: 12px; height: 9px;
            }
            QComboBox QAbstractItemView {
                background: #25283a; color: #f5f4ff;
                border: 1px solid #7d6695;
                outline: 0px;
                selection-background-color: #654778;
                selection-color: #ffffff;
                padding: 3px;
            }
            QComboBox QAbstractItemView::item {
                min-height: 24px; padding: 4px 8px;
                color: #f5f4ff;
            }
            QComboBox QAbstractItemView::item:hover {
                background: #39435c; color: #ffffff;
            }
            QComboBox QAbstractItemView::item:selected {
                background: #655083; color: #ffffff;
            }
            QFormLayout { spacing: 9px; }
            QLabel { color: #e6e9f5; }
            QPushButton {
                background: #2a3244; color: #f0f3ff;
                border: 1px solid #526079; border-radius: 7px;
                padding: 8px 11px; font-weight: 600;
            }
            QPushButton:hover { background: #35465e; border-color: #51d5d9; }
            QPushButton:pressed { background: #215465; }
            QPushButton:disabled { background: #1d222d; color: #777f91; border-color: #343947; }
            QPushButton#DeleteSelectedButton, QPushButton#DeletePropertyButton {
                background: #3e2a41; border-color: #b86187; color: #ffd9e8;
            }
            QPushButton#DeleteSelectedButton:hover, QPushButton#DeletePropertyButton:hover {
                background: #593047; border-color: #fa86ad;
            }
            QPushButton#ClearAllButton {
                background: #503039; border-color: #c87970; color: #ffe2d9;
            }
            QPushButton#ClearAllButton:hover { background: #6a3d45; border-color: #ffad8b; }
            QToolBar#BrandBar {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1b172b,stop:0.6 #30213e,stop:1 #19182b);
                border-bottom: 1px solid #4d385f; padding: 0px 8px; spacing: 0px;
            }
            QLabel#BrandLogo { background: transparent; color: #36e0d9; font-size: 20px; font-weight: 700; }
            QLabel#BrandName { background: transparent; color: #fbf8ff; font-size: 15px; font-weight: 700; }
            QLabel#VersionChip { background: #493328; color: #ffcc72; border: 1px solid #b77c39; border-radius: 5px; font-size: 10px; font-weight: 700; padding: 2px 7px; }
            QToolBar#MainToolbar {
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #161a27,stop:1 #10141d);
                border-bottom: 1px solid #3a4155; padding: 2px 6px; spacing: 6px;
            }
            QToolBar::separator { background: #51465c; width: 1px; margin: 3px 5px; }
            QToolButton {
                background: #20313e; color: #f1f8ff;
                border: 1px solid #476073; border-radius: 6px;
                padding: 3px 6px; font-size: 11px; font-weight: 600;
            }
            QToolButton:hover { background: #2e4a5d; border-color: #5ee4dc; }
            QToolButton:pressed { background: #205260; }
            QToolButton:disabled { background: #1e2330; color: #778092; border-color: #333c4b; }
            QToolButton[uiRole="neutral"] { background: #262631; color: #f0eef9; border-color: #4a4659; }
            QToolButton[uiRole="neutral"]:hover { background: #32313d; border-color: #666174; }
            QToolButton[uiRole="primary"] { background: #17ccc0; color: #0c2630; border-color: #22dcd0; }
            QToolButton[uiRole="primary"]:hover { background: #5be3d7; }
            QToolButton[uiRole="success"] { background: #196b48; color: #eaffe9; border-color: #32bc75; }
            QToolButton[uiRole="success"]:hover { background: #218557; }
            QSlider::groove:horizontal { height: 6px; background: #3b4256; border-radius: 3px; }
            QSlider::sub-page:horizontal { background: #16c6c1; border-radius: 3px; }
            QSlider::handle:horizontal { background: #ff7da2; width: 14px; margin: -5px 0; border-radius: 7px; }
            QScrollBar:vertical { width: 10px; background: #171a24; }
            QScrollBar::handle:vertical { background: #614c7a; border-radius: 5px; min-height: 23px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar:horizontal { height: 10px; background: #171a24; }
            QScrollBar::handle:horizontal { background: #614c7a; border-radius: 5px; min-width: 20px; }
            QToolTip { color: #f5efff; background: #32304a; border: 1px solid #9a7fc1; }
            QStatusBar { background: #151a25; color: #acc3d7; border-top: 1px solid #343c4f; }
            QMenu { background: #252536; border: 1px solid #6d557f; }
            QMenu::item:selected { background: #5b3857; }
        '''.replace('__COMBO_ARROW__',
            (pathlib.Path(__file__).parent / 'assets' / 'ui_icons' / 'expand.png')
            .resolve().as_posix()))

    def _size_initial_panes(self):
        """Set proportions after QMainWindow has completed initial docking."""
        if getattr(self, '_panes_initialized', False):
            return
        self._panes_initialized = True
        self.resizeDocks([self.widgets_dock], [295], Qt.Horizontal)
        self.resizeDocks([self.properties_dock], [372], Qt.Horizontal)
        self.resizeDocks([self.widgets_dock, self.theme_settings_dock], [520, 265], Qt.Vertical)
        self.resizeDocks([self.properties_dock, self.application_settings_dock], [430, 350], Qt.Vertical)
        self.workbench_split.setSizes([540, 205])
        self.fit_canvas()

    def _document_snapshot(self):
        if self.design is None:
            return None
        return json.dumps(self.design, sort_keys=True, separators=(',', ':'), ensure_ascii=False)

    def _is_modified(self):
        return self.design is not None and self._clean_snapshot != self._document_snapshot()

    def _mark_clean(self):
        self._clean_snapshot = self._document_snapshot()
        self._update_document_chip()

    def _refresh_dirty_indicator(self):
        if not self.is_loading:
            self._update_document_chip()

    def _update_document_chip(self):
        path = self.project_path or self.native_theme_path
        label = pathlib.Path(path).name if path else 'Untitled Theme'
        changed = self._is_modified()
        label += ' *' if changed else ''
        if self.document_chip.text() != label:
            self.document_chip.setText(label)
        self.document_chip.setToolTip(
            (str(path) if path else 'Untitled editable theme') +
            (' — unsaved changes' if changed else ' — no unsaved changes'))
        window_title = f'Turing Theme Studio - v{STUDIO_VERSION}' + (' *' if changed else '')
        if self.windowTitle() != window_title:
            self.setWindowTitle(window_title)

    def _confirm_save_before_replacing(self):
        """True only when safe to discard the current in-memory document.

        Cancelling the save file picker, failed validation or failed disk writes
        all block the destructive operation. Save an editable JSON for native
        documents so editor-only Cards/Images/Static Text remain recoverable.
        """
        if not self._is_modified():
            return True
        answer = dialog_question(self, 'Unsaved changes',
            'This theme has unsaved changes. Save your changes before continuing?',
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Cancel)
        if answer == QMessageBox.No:
            return True
        if answer != QMessageBox.Yes:
            return False
        # When editing a native theme, a .data export flattens Common objects;
        # favor JSON on confirmation to avoid losing editability silently.
        return bool(self.save_project(as_new=self.project_path is None))

    def _orientation_change_allowed(self):
        """Only a blank, newly editable canvas can change shape safely."""
        if self.design is None or self.design.get('widgets'):
            return False
        # Native files have an orientation-specific serialized scaffold, which
        # must not be transposed even if the currently visible canvas is empty.
        if 'native_base64' in self.design:
            return False
        return not any(self.design.get(field) for field in
                       ('background_image', 'native_osd_image', 'native_overlay_image'))

    def _sync_orientation_controls(self):
        if self.design is None:
            return
        self.orientation_combo.blockSignals(True)
        index = self.orientation_combo.findData(self.design['orientation'])
        if index >= 0:
            self.orientation_combo.setCurrentIndex(index)
        self.orientation_combo.setEnabled(self._orientation_change_allowed())
        self.orientation_combo.blockSignals(False)

    def orientation_changed(self, index):
        if self.is_loading or self.design is None or index < 0:
            return
        requested = self.orientation_combo.itemData(index)
        if requested not in ('portrait', 'landscape') or requested == self.design['orientation']:
            return
        if not self._orientation_change_allowed():
            self._sync_orientation_controls()
            return
        self.design['orientation'] = requested
        self.refresh_all()
        self.statusBar().showMessage(f'Canvas orientation: {requested.title()}')

    def update_bar_style_labels(self, prefix):
        mode, choose, path_label = self.bar_style_controls[prefix]
        controls = self.bar_style_widgets[prefix]
        bitmap_mode = mode.currentData() == 'bitmap'
        controls['color_row'].setVisible(not bitmap_mode)
        controls['gradient_row'].setVisible(bitmap_mode)
        self.stock_gradient_pickers[prefix].setVisible(bitmap_mode)
        path_label.setVisible(bitmap_mode)
        color = QColor(self.bar_style.get(prefix + '_color', '#000000'))
        if not color.isValid():
            color = QColor('#000000')
        show_color_swatch(controls['color_swatch'], normalized_qt_color(color), 'BarColorSwatch')
        color_input = controls['color_hex']
        color_input.blockSignals(True)
        color_input.setText(normalized_qt_color(color))
        color_input.blockSignals(False)
        bitmap = self.bar_style.get(prefix + '_bitmap', '')
        path_label.set_full_text(bitmap if bitmap else 'No BMP selected')
        preview = controls['gradient_preview']
        pixmap = QPixmap(str(bitmap)) if bitmap else QPixmap()
        icon_width = COLOR_SWATCH_WIDTH - 4
        icon_height = COLOR_SWATCH_HEIGHT - 4
        if not pixmap.isNull():
            sample = pixmap.scaled(icon_width, icon_height,
                                   Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        else:
            sample = QPixmap(icon_width, icon_height)
            painter = QPainter(sample)
            gradient = QLinearGradient(0, 0, icon_width, 0)
            gradient.setColorAt(0, QColor('#38d3ca'))
            gradient.setColorAt(0.5, QColor('#9575dd'))
            gradient.setColorAt(1, QColor('#ffaf62'))
            painter.fillRect(sample.rect(), QBrush(gradient))
            painter.end()
        preview.setIcon(QIcon(rounded_swatch_pixmap(sample)))
        preview.setIconSize(QSize(icon_width, icon_height))
        preview.setToolTip(bitmap or 'No BMP selected')

    def pick_bar_color(self, prefix):
        """Allow clicking either bar color swatch to choose a solid color."""
        current = QColor(self.bar_style.get(prefix + '_color', '#000000'))
        if not current.isValid():
            current = QColor('#000000')
        caption = 'Foreground' if prefix == 'front' else 'Background'
        selected = choose_theme_color(current, self, f'{caption} Bar Color')
        if not selected.isValid():
            return  # Cancel leaves the previous color and preview untouched.
        value = normalized_qt_color(selected)
        self.bar_style[prefix + '_color'] = value
        self.bar_style[prefix + '_mode'] = 'color'
        self.application_preferences.setValue('bar/' + prefix + '_color', value)
        self.application_preferences.setValue('bar/' + prefix + '_mode', 'color')
        mode, _, _ = self.bar_style_controls[prefix]
        mode.blockSignals(True)
        mode.setCurrentIndex(max(0, mode.findData('color')))
        mode.blockSignals(False)
        self.update_bar_style_labels(prefix)
        self.repaint_bar_preview()

    def bar_color_code_changed(self, prefix):
        proposed = self.bar_style_widgets[prefix]['color_hex'].text().strip()
        if not (proposed.lower() == 'transparent' or re.fullmatch(
                r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', proposed)):
            self.update_bar_style_labels(prefix)
            return
        value = normalized_qt_color(proposed)
        self.bar_style[prefix + '_color'] = value
        self.bar_style[prefix + '_mode'] = 'color'
        self.application_preferences.setValue('bar/' + prefix + '_color', value)
        self.application_preferences.setValue('bar/' + prefix + '_mode', 'color')
        mode, _, _ = self.bar_style_controls[prefix]
        mode.blockSignals(True)
        mode.setCurrentIndex(max(0, mode.findData('color')))
        mode.blockSignals(False)
        self.update_bar_style_labels(prefix)
        self.repaint_bar_preview()

    def bar_style_changed(self, prefix):
        mode, _, _ = self.bar_style_controls[prefix]
        self.bar_style[prefix+'_mode'] = mode.currentData()
        self.application_preferences.setValue('bar/'+prefix+'_mode', mode.currentData())
        self.update_bar_style_labels(prefix)
        self.repaint_bar_preview()

    def stock_gradient_selected(self, prefix):
        picker = self.stock_gradient_pickers[prefix]
        selected = picker.currentData()
        if not selected:
            return
        self.bar_style[prefix+'_bitmap'] = str(selected)
        self.bar_style[prefix+'_mode'] = 'bitmap'
        self.application_preferences.setValue('bar/'+prefix+'_bitmap', str(selected))
        self.application_preferences.setValue('bar/'+prefix+'_mode', 'bitmap')
        mode, _, _ = self.bar_style_controls[prefix]
        # Avoid reentrant mode change when selecting a stock resource.
        mode.blockSignals(True)
        mode.setCurrentIndex(mode.findData('bitmap'))
        mode.blockSignals(False)
        self.update_bar_style_labels(prefix)
        self.repaint_bar_preview()

    def choose_bar_style(self, prefix):
        mode, _, _ = self.bar_style_controls[prefix]
        if mode.currentData() == 'bitmap':
            old = self.bar_style.get(prefix+'_bitmap', '')
            selected,_ = dialog_open_file(
                self, 'Select stock statusbar gradient BMP', old, 'Bitmap (*.bmp);;Images (*.png *.bmp)')
            if not selected: return
            if QPixmap(selected).isNull():
                dialog_warning(self, 'Invalid bitmap', 'Could not load the selected bitmap.')
                return
            self.bar_style[prefix+'_bitmap'] = selected
            self.application_preferences.setValue('bar/'+prefix+'_bitmap', selected)
            picker = self.stock_gradient_pickers[prefix]
            picker.blockSignals(True)
            picker.setCurrentIndex(0)
            for index in range(1, picker.count()):
                if pathlib.Path(picker.itemData(index)) == pathlib.Path(selected):
                    picker.setCurrentIndex(index)
                    break
            picker.blockSignals(False)
        else:
            # Color mode is edited directly in the HEX field; browse applies only to BMP.
            return
        self.update_bar_style_labels(prefix)
        self.repaint_bar_preview()

    def repaint_bar_preview(self):
        WidgetItem.app_bar_style = self.bar_style
        for item in self.items.values():
            if item.data.get('kind') == 'bar': item.update()

    def _current_preview_metric(self):
        """Return a native sensor Text widget, never actual User Defined text."""
        widget = self.get_widget(self.current_key)
        if (widget and widget.get('kind') == 'text'
                and not str(widget.get('name', '')).startswith('userDefine')):
            return str(widget['name'])
        return None

    def _apply_preview_metric_value(self, name, text):
        """Change a mock sample and its bounds, not design/native data."""
        old = self.preview_samples.get(name)
        default = None if name in ('Date', 'Time') else SAMPLES.get(name, '42')
        if text is None:
            self.preview_samples[name] = default
            self.application_preferences.remove('preview/value/' + name)
        else:
            self.preview_samples[name] = text
            self.application_preferences.setValue('preview/value/' + name, text)
        if name in ('InternetUp', 'InternetDown'):
            self.application_preferences.remove('preview/network/' + name)
        if old != self.preview_samples[name]:
            item = self.items.get('text:' + name)
            if item is not None:
                item.refresh_style()   # Recompute short/long ink and selection bounds.
            if self.current_key == 'text:' + name:
                self.refresh_intrinsic_size()
        self.statusBar().showMessage(f'{pretty_name(name)} preview updated (preview only)')

    def metric_preview_value_changed(self):
        name = self._current_preview_metric()
        if not name or self.is_loading:
            return
        text = self.preview_value_edit.text().strip()
        if not text:
            self.metric_preview_value_reset()
            return
        if name in ('InternetUp', 'InternetDown') and not valid_network_preview_sample(text):
            self.preview_value_edit.blockSignals(True)
            self.preview_value_edit.setText(str(self.preview_samples.get(name) or SAMPLES[name]))
            self.preview_value_edit.blockSignals(False)
            self.statusBar().showMessage('Network preview must be numeric, e.g. 0, 0.1, 1.2, 80.0.')
            return
        self._apply_preview_metric_value(name, text)
        if self.preview_value_edit.text() != text:
            self.preview_value_edit.blockSignals(True)
            self.preview_value_edit.setText(text)
            self.preview_value_edit.blockSignals(False)

    def metric_preview_value_reset(self):
        name = self._current_preview_metric()
        if not name:
            return
        self._apply_preview_metric_value(name, None)
        self.preview_value_edit.blockSignals(True)
        self.preview_value_edit.setText('' if name in ('Date', 'Time')
                                        else str(self.preview_samples[name]))
        self.preview_value_edit.blockSignals(False)

    def update_brightness_preview(self, value):
        self.brightness_label.setText(f'{value}%')
        overlay = getattr(self, 'brightness_overlay', None)
        if overlay is not None and overlay.scene() is self.scene:
            overlay.setOpacity(1.0 - value/100.0)

    def update_path_labels(self):
        theme_dir = self.native_theme_directory()
        self.theme_dir_label.set_full_text(theme_dir)
        config_path = str(self.stock_config_path) if self.stock_config_path else 'Not selected'
        self.config_path_label.set_full_text(config_path)

    def select_themes_directory(self):
        directory = dialog_select_directory(self, 'Select themes directory', self.native_theme_directory())
        if not directory:
            return
        self.themes_directory = pathlib.Path(directory)
        self.application_preferences.setValue('paths/themes_directory', str(self.themes_directory))
        self.update_path_labels()
        self.refresh_stock_gradient_choices()

    def select_app_configuration(self):
        default_path = str(self.stock_config_path) if self.stock_config_path else str(pathlib.Path(self.native_theme_directory()) / 'AppConfig.data')
        path, _ = dialog_open_file(
            self, 'Select AppConfig.data (location only)', default_path,
            'Turing application config (AppConfig.data);;Data files (*.data)'
        )
        if not path:
            return
        candidate = pathlib.Path(path)
        if candidate.name.lower() != 'appconfig.data':
            dialog_warning(self, 'Invalid configuration', 'Please select AppConfig.data.')
            return
        self.stock_config_path = candidate
        self.application_preferences.setValue('paths/app_config', str(candidate))
        self.update_path_labels()
        self.refresh_stock_gradient_choices()

    def refresh_stock_gradient_choices(self):
        # Prefer the user-selected AppConfig location, then selected theme folder.
        location = self.stock_config_path or self.themes_directory
        self.stock_gradients = stock_gradient_files(location, candidates=[self.themes_directory] if self.themes_directory else [])
        for prefix, picker in self.stock_gradient_pickers.items():
            active = self.bar_style.get(prefix+'_bitmap', '')
            picker.blockSignals(True)
            picker.clear()
            picker.addItem('Select Stock Gradient…', '')
            for title, bitmap_path in self.stock_gradients.items():
                picker.addItem(title, bitmap_path)
            index = picker.findData(active)
            picker.setCurrentIndex(max(0, index))
            picker.setEnabled(bool(self.stock_gradients))
            picker.blockSignals(False)

    def prompt_new(self):
        orientation, ok = dialog_select_item(self, 'New theme', 'Canvas orientation', ['Landscape 480 × 320', 'Portrait 320 × 480'], 0)
        if ok and self._confirm_save_before_replacing():
            self.new_project('landscape' if orientation.startswith('Landscape') else 'portrait')

    def new_project(self, orientation):
        self.design = {'version': 1, 'orientation': orientation, 'background': '#101827', 'background_image': None, 'widgets': []}
        self._hidden_components.clear()
        self.project_path = None
        self.native_theme_path = None
        self.refresh_all()
        self._mark_clean()
        self.statusBar().showMessage('New blank design. Double-click or drag a toolbox widget onto the canvas.')

    def refresh_all(self):
        self.is_loading = True
        self.current_key = None
        self.selected_image_role = None
        self.image_items_by_role = {}
        self.items.clear()
        self.scene.clear()
        width, height = (480, 320) if self.design['orientation'] == 'landscape' else (320, 480)
        self.scene.setSceneRect(0, 0, width, height)
        self.scene.setBackgroundBrush(self.view.checker_brush)
        # Native roles established with Test2.data:
        # backImg = base background; osdImg = UI bitmap;
        # osdWithFontBack = optional separate resource with its own enable/use flags.
        # Do not draw the third bitmap as the default visible UI layer.
        imported = 'native_base64' in self.design
        WidgetItem.arc_preview_scale = PREVIEW_RADIUS_RATIO
        mode = self.native_image_mode.currentIndex()
        from preview_layers import preview_image_fields
        preview_fields = preview_image_fields(mode)
        common_images_visible = 'native_osd_image' in preview_fields
        self.canvas_background = QGraphicsRectItem(0, 0, width, height)
        self.canvas_background.setPen(Qt.NoPen)
        self.canvas_background.setBrush(QBrush(QColor(self.design['background'])))
        self.canvas_background.setZValue(-10000)
        self.scene.addItem(self.canvas_background)
        self.canvas_background_image = None
        self.canvas_overlay_image = None
        self.canvas_osd_image = None

        def add_bitmap(encoded, z, role, is_ui=False):
            pix = pixmap_from_base64(encoded)
            if pix.isNull():
                return None
            if is_ui:
                # This transform is presentation-only: the encoded source and
                # the native .data writer retain their original image bytes.
                from PySide6.QtGui import QTransform
                degrees = int(self.ui_image_orientation.currentData() or 0) % 360
                if degrees:
                    pix = pix.transformed(QTransform().rotate(degrees), Qt.SmoothTransformation)
            # Keep alpha and layer order. We scale only for preview; the source
            # bytes remain intact in the JSON model and native .data writer.
            if (pix.width(), pix.height()) != (width, height):
                pix = pix.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            item = CanvasImageItem(pix, role)
            item.setZValue(z)
            self.scene.addItem(item)
            self.image_items_by_role[role] = item
            item.setVisible('layer:' + role not in self._hidden_components)
            return item

        if 'background_image' in preview_fields:
            self.canvas_background_image = add_bitmap(self.design.get('background_image'), -9999, 'background')
        if 'native_osd_image' in preview_fields:
            # A JSON-origin project can also carry a native UI bitmap. Show it
            # under Common Images, matching the native .data export.
            self.canvas_osd_image = add_bitmap(self.design.get('native_osd_image'), -9998, 'ui', is_ui=True)
        if imported and 'native_overlay_image' in preview_fields:
            # Third bitmap is inspectable explicitly, not drawn as UI by default.
            self.canvas_overlay_image = add_bitmap(self.design.get('native_overlay_image'), -9998, 'overlay', is_ui=True)
        if 'background_image' not in preview_fields:
            self.canvas_background.setBrush(QBrush(QColor('#000000')))
        # Clip all live widgets to the native display's physical viewport.
        # QGraphicsScene.setSceneRect alone does NOT clip graphics items.
        self.canvas_clip = QGraphicsRectItem(0,0,width,height)
        self.canvas_clip.setPen(Qt.NoPen)
        self.canvas_clip.setBrush(Qt.NoBrush)
        self.canvas_clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape,True)
        # The clipping frame must not intercept clicks intended for image layers.
        self.canvas_clip.setAcceptedMouseButtons(Qt.NoButton)
        self.canvas_clip.setZValue(0)
        self.scene.addItem(self.canvas_clip)
        self.view.setSceneRect(-10, -10, width + 20, height + 20)
        border = QGraphicsRectItem(0, 0, width, height)
        border.setPen(QPen(QColor('#6f8199'), 1))
        border.setBrush(Qt.NoBrush)
        border.setAcceptedMouseButtons(Qt.NoButton)
        border.setZValue(-1)
        self.scene.addItem(border)
        self.canvas_border = border
        self._sync_orientation_controls()
        self.update_background_swatch()
        self.clear_bg_image_button.setEnabled(bool(self.design.get('background_image')))
        self.clear_ui_image_button.setEnabled(bool(self.design.get('native_osd_image')))
        self.x_spin.setMaximum(width - 1)
        self.y_spin.setMaximum(height - 1)
        # Group by sensor rather than native slot: one row per element.
        expanded_categories = {
            self.toolbox.topLevelItem(i).data(0, Qt.UserRole)
            for i in range(self.toolbox.topLevelItemCount())
            if self.toolbox.topLevelItem(i).isExpanded()
        }
        first_build = self.toolbox.topLevelItemCount() == 0
        self.toolbox.clear()
        slots = available(self.design['orientation'])
        names = {name for _, name in slots.values()}
        # Preserve the exact catalog and order requested by the user. For native
        # sensors without a matching slot in this orientation, show no entry;
        # Common elements are independent JSON-backed design widgets.
        for category, group_names in GROUPS.items():
            selected_names = [name for name in group_names
                              if name in ('CommonText', 'CommonStaticText', 'CommonIcon', 'CommonImage', 'CommonCard') or name in names]
            self._add_toolbox_category(category, selected_names,
                (first_build and category in ('CPU', 'COMMON')) or category in expanded_categories)
        self.canvas_note.set_full_text(
            f'{self.design["orientation"].title()} {width} × {height}  ·  '
            'Drag Widgets to Canvas  ·  Arrow keys: 1px / Shift+Arrow: 10px  ·  Ctrl+Wheel to Zoom')
        self._update_document_chip()
        for widget in self.design['widgets']:
            self._create_canvas_item(widget)
            key = widget['kind'] + ':' + widget['name']
            self.items[key].setVisible(
                key not in self._hidden_components and
                (widget['kind'] not in ('image', 'card', 'static_text') or common_images_visible)
            )
        # Preview-only optical dimming, independent of hardware backlight.
        # Accept no mouse input so the canvas stays fully editable underneath.
        self.brightness_overlay = QGraphicsRectItem(0, 0, width, height)
        self.brightness_overlay.setPen(Qt.NoPen)
        self.brightness_overlay.setBrush(QColor('#000000'))
        self.brightness_overlay.setZValue(100000)
        self.brightness_overlay.setAcceptedMouseButtons(Qt.NoButton)
        self.brightness_overlay.setOpacity(1.0 - self.brightness_slider.value()/100.0)
        self.scene.addItem(self.brightness_overlay)
        self.common_serial = max([int(w['name'].rsplit('_',1)[-1]) for w in self.design['widgets'] if w['kind'] in ('image','card','custom','static_text') and w['name'].rsplit('_',1)[-1].isdigit()] or [0])
        self.update_layers()
        self._refresh_toolbox_availability()
        self._filter_toolbox()
        self.update_inspector()
        self.is_loading = False
        self.fit_canvas()

    def _add_toolbox_category(self, title, names, expanded=True):
        parent = QTreeWidgetItem([title])
        parent.setFlags(Qt.ItemIsEnabled)
        parent.setData(0, Qt.UserRole, title)
        parent.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicatorWhenChildless)
        parent.setSizeHint(0, QSize(0, 44))
        accent = CATEGORY_ACCENTS.get(title, '#96d4dc')
        parent.setIcon(0, editor_icon('category_' + title, accent, CATEGORY_GLYPHS.get(title, '+')))
        self.toolbox.addTopLevelItem(parent)
        for name in names:
            child = QTreeWidgetItem([pretty_name(name)])
            child.setData(0, Qt.UserRole, name)
            child.setIcon(0, editor_icon('widget_' + ('CommonImage' if name == 'CommonIcon' else name), '#dde3ee', '•'))
            child.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
            child.setToolTip(0, 'Drag to canvas or double-click to add')
            child.setSizeHint(0, QSize(0, 27))
            parent.addChild(child)
        parent.setExpanded(expanded)

    def _sync_toolbox_category_arrow(self, item):
        if item.parent() is not None:
            return
        self.toolbox.viewport().update(self.toolbox.visualItemRect(item))

    def _filter_toolbox(self, query=""):
        query = query.strip().casefold()
        only_available = (getattr(self, 'widget_availability_filter', None) is not None
                          and self.widget_availability_filter.isChecked())
        for index in range(self.toolbox.topLevelItemCount()):
            category = self.toolbox.topLevelItem(index)
            category_matches = query in str(category.data(0, Qt.UserRole)).casefold()
            any_visible = False
            for child_index in range(category.childCount()):
                child = category.child(child_index)
                match = not query or category_matches or query in child.text(0).casefold()
                if only_available and not (child.flags() & Qt.ItemIsEnabled):
                    match = False
                child.setHidden(not match)
                any_visible = any_visible or match
            category.setHidden(not any_visible)
            if query and any_visible:
                category.setExpanded(True)

    def _refresh_toolbox_availability(self):
        """Render exact native type support and grey consumed native slots."""
        slots = available(self.design['orientation'])
        used = {w['kind'] + ':' + w['name'] for w in self.design['widgets']}
        for index in range(self.toolbox.topLevelItemCount()):
            category = self.toolbox.topLevelItem(index)
            for offset in range(category.childCount()):
                child = category.child(offset)
                name = child.data(0, Qt.UserRole)
                if name == 'CommonStaticText':
                    descriptors = [('text', True)]
                elif name == 'CommonText':
                    descriptors = [('text', first_free_user_text_slot(
                        self.design['orientation'], self.design['widgets']) is not None)]
                elif name in ('CommonIcon', 'CommonImage'):
                    descriptors = [('image', True)]
                elif name == 'CommonCard':
                    descriptors = [('card', True)]
                else:
                    descriptors = [(kind, f'{kind}:{native_name}' not in used)
                                   for kind, native_name in native_choices(name, slots)]
                enabled = any(free for _, free in descriptors)
                child.setData(0, Qt.UserRole + 4, tuple(descriptors))
                flags = child.flags()
                child.setFlags((flags | Qt.ItemIsEnabled) if enabled
                               else (flags & ~Qt.ItemIsEnabled))
                child.setForeground(0, QBrush(QColor('#e3edf8' if enabled else '#718092')))
                if not enabled and child.isSelected():
                    child.setSelected(False)
                state = ', '.join(kind.title() + (': available' if free else ': in use')
                                  for kind, free in descriptors)
                if name == 'CommonText' and not enabled:
                    state += ' (native user-defined slot limit reached)'
                child.setToolTip(0, state +
                    ('\nDrag to canvas or double-click to add.' if enabled else
                     '\nAll supported types are currently in use.'))
        self.toolbox.viewport().update()
        self._filter_toolbox()

    def toolbox_item_activated(self, item, column):
        name = item.data(0, Qt.UserRole)
        if name and item.parent() is not None and (item.flags() & Qt.ItemIsEnabled):
            self.add_widget(name, 22, 30)

    def visual_type_changed(self, index):
        if self.is_loading or index < 0: return
        widget = self.get_widget(self.current_key)
        if not widget: return
        choice = self.type_combo.itemData(index)
        if not isinstance(choice, (tuple, list)) or len(choice) != 2:
            return
        new_kind, new_name = choice
        if (new_kind, new_name) == (widget['kind'], widget['name']): return
        new_key = new_kind + ':' + new_name
        valid = choices_for_widget(widget, available(self.design['orientation']))
        if (new_kind, new_name) not in valid or self.get_widget(new_key):
            # Refresh in case a stale selection/other change occupied the slot.
            self.update_inspector()
            return
        old_key = self.current_key
        was_hidden = old_key in self._hidden_components
        self._hidden_components.discard(old_key)
        if old_key in self.items:
            self.scene.removeItem(self.items.pop(old_key))
        widget['kind'], widget['name'] = new_kind, new_name
        # Changing a *slot* must not carry over properties of another native
        # object (in particular, long-text flags or Date-only offsets).
        for prop in ('width', 'height', 'radius', 'stroke', 'start_percentage',
                     'subsection', 'back_color', 'native_is_long_string',
                     'native_glyph_width', 'native_glyph_height',
                     'native_date_dx', 'native_date_dy',
                     'font_size', 'font_spacing', 'color', 'text'):
            widget.pop(prop, None)
        if new_kind == 'text':
            native_defaults = native_default_text_styles(self.design['orientation']).get(new_name, {})
            widget['native_is_long_string'] = bool(native_defaults.get('native_is_long_string', False))
        self._create_canvas_item(widget)
        if was_hidden:
            self._hidden_components.add(new_key)
            self.items[new_key].setVisible(False)
        self.update_layers()
        self._refresh_toolbox_availability()
        self.select_key(new_key)
        self.statusBar().showMessage(f'{pretty_name(new_name)} changed to {new_kind.title()}')

    def _create_canvas_item(self, widget):
        key = widget['kind'] + ':' + widget['name']
        item = WidgetItem(key, widget, preview_samples=self.preview_samples)
        if widget['kind'] in ('image', 'card', 'static_text') and self.native_image_mode.currentIndex() == 1:
            # The Background-only preview suppresses baked UI elements.
            item.setVisible(False)
        if widget['kind'] == 'text':
            # Every text slot inherits its actual native stock style when an
            # editable JSON project omits a property. The exporter already
            # inherits these font properties; the Qt preview must do likewise.
            # Explicit JSON/imported values override these defaults.
            defaults = native_default_text_styles(self.design['orientation']).get(widget['name'], {})
            item.native_preview_defaults = defaults
            item.refresh_style()
        item.moved.connect(self.canvas_moved)
        item.activated.connect(self.select_key)
        item.resized.connect(self.canvas_resized)
        item.resize_finished.connect(self.canvas_resize_finished)
        item.setParentItem(self.canvas_clip)
        item.resize_grip.reposition()
        self.items[key] = item

    def update_zoom_label(self, scale=None):
        if scale is None:
            scale = self.view.transform().m11()
        self.zoom_percent.setText(f'{scale * 100:.0f}%')

    def zoom_by(self, direction):
        current = self.view.transform().m11()
        target = stepped_zoom(current, direction)
        if target != current:
            self.view.scale(target / current, target / current)
        self.update_zoom_label()

    def fit_canvas(self):
        self.view.fitInView(self.view.sceneRect(), Qt.KeepAspectRatio)
        self.update_zoom_label()

    def get_widget(self, key):
        return next((w for w in self.design['widgets'] if w['kind'] + ':' + w['name'] == key), None)

    def add_widget(self, name, x=20, y=20):
        # Toolbox stores the sensor name; native representation is picked here.
        # Accept the previous kind:name form for old drag sources.
        if ':' in name:
            source_kind, source_name = name.split(':', 1)
            name = metric_for_native_slot(source_kind, source_name)
        if name == 'CommonStaticText':
            self.common_serial += 1
            identifier = f'{name}_{self.common_serial}'
            widget = {'kind': 'static_text', 'name': identifier,
                      'x': max(0, x), 'y': max(0, y), 'z_index': 10,
                      'text': 'Static Text', 'font_size': 18,
                      'font_spacing': 0, 'color': '#FFFFFF'}
            self.design['widgets'].append(widget)
            self._create_canvas_item(widget)
            self.update_layers()
            self.select_key('static_text:' + identifier)
            return
        if name == 'CommonText':
            slot = first_free_user_text_slot(self.design['orientation'],
                                              self.design['widgets'])
            if slot is None:
                self.statusBar().showMessage(
                    'All native user-defined text slots are in use. '
                    'Remove an existing Text component to add another.')
                return
            defaults = native_default_text_styles(self.design['orientation']).get(slot, {})
            widget = {'kind': 'text', 'name': slot,
                      'x': max(0, x), 'y': max(0, y),
                      'font_size': 18,
                      'font_spacing': defaults.get('font_spacing', 0),
                      'native_is_long_string': True,
                      'text': 'Custom Text'}
            self.design['widgets'].append(widget)
            self._create_canvas_item(widget)
            self.update_layers()
            self._refresh_toolbox_availability()
            self.select_key('text:' + slot)
            self.statusBar().showMessage('Added Text at ' + str((widget['x'], widget['y'])))
            return
        if name == 'CommonCard':
            self.common_serial += 1
            identifier = f'{name}_{self.common_serial}'
            widget = {'kind': 'card', 'name': identifier,
                      'x': max(0, x), 'y': max(0, y), 'z_index': 10,
                      'width': 120, 'height': 80, 'border_radius': 12,
                      'border_width': 1, 'border_color': '#6A91BD',
                      'background_color': '#243447'}
            self.design['widgets'].append(widget)
            self._create_canvas_item(widget)
            self.update_layers()
            self.select_key('card:' + identifier)
            return
        if name == 'CommonIcon':
            # Select before adding: cancelling leaves the project unchanged.
            default_color = '#A5DD6E'
            try:
                browser = IconBrowserDialog(color=default_color, parent=self)
                if browser.exec() != QDialog.Accepted or not browser.choice:
                    return
                icon_name = browser.choice
                rendered = icon_png_base64(icon_name, default_color, 28, 28)
            except Exception as exc:
                dialog_warning(self, 'Icon browser unavailable', str(exc))
                return
            self.common_serial += 1
            identifier = f'CommonIcon_{self.common_serial}'
            widget = {'kind': 'image', 'name': identifier,
                      'x': max(0, int(x)), 'y': max(0, int(y)), 'z_index': 10,
                      'width': 28, 'height': 28,
                      'icon_pack_name': icon_name, 'color': default_color,
                      'image_data': rendered}
            self.design['widgets'].append(widget)
            self._create_canvas_item(widget)
            self.update_layers()
            self._refresh_toolbox_availability()
            self.select_key('image:' + identifier)
            self.statusBar().showMessage(f'Added Icon {icon_name}; editable in Properties.')
            return
        if name == 'CommonImage':
            self.common_serial += 1
            kind = 'image'
            identifier = f'{name}_{self.common_serial}'
            widget = {'kind': kind, 'name': identifier,
                      'x': max(0, x), 'y': max(0, y), 'z_index': 10,
                      'text': '',
                      'width': 120, 'height': 80}
            self.design['widgets'].append(widget)
            self._create_canvas_item(widget)
            self.update_layers()
            self.select_key(kind + ':' + identifier)
            if kind == 'image': self.pick_widget_image()
            return
        slots = available(self.design['orientation'])
        metric = metric_for_native_slot(*name.split(':', 1)) if ':' in name else name
        used = {w['kind'] + ':' + w['name'] for w in self.design['widgets']}
        choice = first_unused_choice(metric, slots, used)
        if choice is None:
            existing = next((w for w in self.design['widgets']
                             if metric_for_native_slot(w['kind'], w['name']) == metric), None)
            if existing:
                self.select_key(existing['kind'] + ':' + existing['name'])
                self.statusBar().showMessage(
                    f'All native visualization types for {pretty_name(metric)} are already in use.')
            return
        kind, native_name = choice
        width, height = (480, 320) if self.design['orientation'] == 'landscape' else (320, 480)
        widget = {'kind': kind, 'name': native_name,
                  'x': max(0, min(x, width - 1)), 'y': max(0, min(y, height - 1))}
        if kind == 'text':
            defaults = native_default_text_styles(self.design['orientation']).get(native_name, {})
            widget['native_is_long_string'] = bool(defaults.get('native_is_long_string', False))
        self.design['widgets'].append(widget)
        self._create_canvas_item(widget)
        self.update_layers()
        self._refresh_toolbox_availability()
        self.select_key(kind + ':' + native_name)
        self.statusBar().showMessage(
            f'Added {pretty_name(metric)} as {kind.title()} at ({widget["x"]}, {widget["y"]})')

    def duplicate_selected(self):
        original = self.get_widget(self.current_key)
        if original is None:
            return
        kind = original['kind']
        if kind == 'text' and original['name'].startswith('userDefine'):
            new_name = first_free_user_text_slot(self.design['orientation'], self.design['widgets'])
            if new_name is None:
                dialog_information(self, 'User Defined Text limit',
                    'All native User Defined Text slots are occupied for this orientation. '
                    'Use Text (Static) if you need additional static labels.')
                return
        elif kind in ('card', 'image', 'static_text'):
            prefix = ('CommonIcon' if kind == 'image' and original.get('icon_pack_name') else
                      {'card': 'CommonCard', 'image': 'CommonImage',
                       'static_text': 'CommonStaticText'}[kind])
            while True:
                self.common_serial += 1
                new_name = f'{prefix}_{self.common_serial}'
                if self.get_widget(kind + ':' + new_name) is None:
                    break
        else:
            return
        duplicate = copy.deepcopy(original)
        if kind == 'text':
            # User Defined native slots may carry different stock defaults.
            # Materialize the source slot's effective visual properties so a
            # duplicate stays visually identical after choosing a new slot.
            source_item = self.items.get(self.current_key)
            if source_item:
                effective = source_item._effective_data()
                for field in ('font_size', 'font_spacing', 'color',
                              'native_is_long_string', 'native_glyph_width',
                              'native_glyph_height'):
                    if field in effective:
                        duplicate[field] = copy.deepcopy(effective[field])
        duplicate['name'] = new_name
        key = kind + ':' + new_name
        self.design['widgets'].append(duplicate)
        self._create_canvas_item(duplicate)
        self.update_layers()
        self._refresh_toolbox_availability()
        self.select_key(key)
        self.statusBar().showMessage(
            f'Duplicated {pretty_name(new_name)} at the original position. ' +
            ('Unlock the copy to move it.' if duplicate.get('locked', False)
             else 'Drag the selected copy to move it.'))

    def canvas_moved(self, key, x, y):
        widget = self.get_widget(key)
        if widget and not widget.get('locked', False):
            widget['x'], widget['y'] = x, y
            if key == self.current_key: self.update_inspector()
            self.update_layers()
            self.statusBar().showMessage(f'{key}: X={x}, Y={y}')

    def nudge_selected(self, dx, dy):
        """Move one selected, unlocked widget by native screen pixels.

        Use its existing setPos -> moved signal -> canvas_moved path so the
        JSON model, Properties X/Y controls, layer list and dirty indicator
        remain in sync. Native bitmap layers are not moveable by this action.
        """
        selected = [item for item in self.scene.selectedItems()
                    if isinstance(item, WidgetItem)]
        if len(selected) != 1:
            return
        item = selected[0]
        widget = self.get_widget(item.key)
        if widget is None:
            return
        if widget.get('locked', False):
            self.statusBar().showMessage('Unlock this component to move it with Arrow keys.')
            return
        width, height = ((480, 320) if self.design['orientation'] == 'landscape'
                         else (320, 480))
        old_x, old_y = round(item.pos().x()), round(item.pos().y())
        x = max(0, min(width - 1, old_x + int(dx)))
        y = max(0, min(height - 1, old_y + int(dy)))
        if (x, y) != (old_x, old_y):
            # The existing item-change callback performs all inspector/model
            # updates; never write a second coordinate or bypass lock checks.
            item.setPos(x, y)

    def _select_native_font_size(self, size):
        """Show Studio font choices, preserving legacy imported sizes."""
        size = int(size)
        self.native_font_combo.blockSignals(True)
        self.native_font_combo.clear()
        for native_size in EDITOR_FONT_SIZES:
            self.native_font_combo.addItem(str(native_size), native_size)
        if size not in EDITOR_FONT_SIZES:
            self.native_font_combo.insertItem(0, f'{size} (existing)', size)
        index = self.native_font_combo.findData(size)
        self.native_font_combo.setCurrentIndex(index)
        self.native_font_combo.blockSignals(False)

    def canvas_resized(self, key):
        """Sync compact inspector values without rebuilding controls on each pixel."""
        if key != self.current_key:
            return
        widget = self.get_widget(key)
        item = self.items.get(key)
        if not widget or not item:
            return
        kind = widget['kind']
        if kind in ('text', 'custom', 'static_text'):
            current_size = self.items[key]._effective_data().get('font_size', 18)
            if kind == 'static_text':
                self.font_spin.blockSignals(True)
                self.font_spin.setValue(current_size)
                self.font_spin.blockSignals(False)
            else:
                self._select_native_font_size(current_size)
            rect = item.boundingRect()
            width, height = round(rect.width()), round(rect.height())
        elif kind == 'arc':
            width = height = widget.get('radius', 85)
        else:
            width = widget.get('width', 150)
            height = widget.get('height', 13)
        for control, value in ((self.size_a, width), (self.size_b, height)):
            control.blockSignals(True)
            control.setValue(max(1, min(480, int(value))))
            control.blockSignals(False)
        self.statusBar().showMessage(
            f'{pretty_name(widget["name"])}: {width} × {height}' +
            (f'  ·  Font {widget["font_size"]}' if kind in ('text', 'custom', 'static_text') else '')
        )

    def canvas_resize_finished(self, key):
        if key == self.current_key:
            self.update_inspector()

    def selection_changed(self):
        if self.is_loading:
            return
        selected = self.scene.selectedItems()
        widget = next((item for item in selected if isinstance(item, WidgetItem)), None)
        image = next((item for item in selected if isinstance(item, CanvasImageItem)), None)
        if widget is not None:
            self.current_key = widget.key
            self.selected_image_role = None
            self._select_layer(self.current_key)
        elif image is not None:
            self.current_key = None
            self.selected_image_role = image.image_role
            self._select_layer('layer:' + image.image_role)
        else:
            self.current_key = None
            self.selected_image_role = None
            self.layers.blockSignals(True)
            self.layers.clearSelection()
            self.layers.setCurrentRow(-1)
            self.layers.blockSignals(False)
        self.update_inspector()

    def select_key(self, key):
        if key not in self.items:
            return
        self.current_key = key
        self.selected_image_role = None
        self.scene.blockSignals(True)
        for k, item in self.items.items():
            item.setSelected(k == key)
        for item in self.image_items_by_role.values():
            item.setSelected(False)
        self.scene.blockSignals(False)
        self._select_layer(key)
        self.update_inspector()

    def select_image_layer(self, role):
        if not self.design.get({'background': 'background_image', 'ui': 'native_osd_image',
                                'overlay': 'native_overlay_image'}.get(role, '')):
            return
        self.current_key = None
        self.selected_image_role = role
        self.scene.blockSignals(True)
        for item in self.items.values():
            item.setSelected(False)
        for image_role, item in self.image_items_by_role.items():
            item.setSelected(image_role == role)
        self.scene.blockSignals(False)
        self._select_layer('layer:' + role)
        self.update_inspector()

    def _select_layer(self, key):
        self.layers.blockSignals(True)
        for i in range(self.layers.count()):
            if self.layers.item(i).data(Qt.UserRole) == key:
                self.layers.setCurrentRow(i)
                break
        self.layers.blockSignals(False)

    def layer_clicked(self, item, previous):
        if item is None:
            return
        key = item.data(Qt.UserRole)
        if not key:
            return
        if str(key).startswith('layer:'):
            self.select_image_layer(str(key)[6:])
        else:
            self.select_key(key)

    def toggle_component_visibility(self, key):
        """Hide/show one canvas item for editing; never alter saved design bytes."""
        valid = {'layer:' + role for role, field in (
            ('ui', 'native_osd_image'), ('background', 'background_image'),
            ('overlay', 'native_overlay_image')) if self.design.get(field)}
        valid.update(w['kind'] + ':' + w['name'] for w in self.design['widgets'])
        if key not in valid:
            return
        hidden = key not in self._hidden_components
        if hidden:
            self._hidden_components.add(key)
        else:
            self._hidden_components.discard(key)
        scene_was_blocked = self.scene.blockSignals(True)
        try:
            if key.startswith('layer:'):
                item = self.image_items_by_role.get(key[6:])
            else:
                item = self.items.get(key)
            if item is not None:
                widget = None if key.startswith('layer:') else self.get_widget(key)
                image_filtered = (widget is not None and widget['kind'] in ('image', 'card', 'static_text')
                                  and self.native_image_mode.currentIndex() == 1)
                item.setVisible(not hidden and not image_filtered)
        finally:
            self.scene.blockSignals(scene_was_blocked)
        self.update_layers()
        self.statusBar().showMessage(
            ('Hidden' if hidden else 'Shown') + ' in editor: ' + key +
            ' (native export unchanged)')

    def toggle_component_lock(self, key):
        """Lock geometry in the editor without touching native theme contents."""
        widget = self.get_widget(key)
        if widget is None:
            return
        locked = not bool(widget.get('locked', False))
        if locked:
            widget['locked'] = True
        else:
            widget.pop('locked', None)  # Keep legacy JSON unchanged when unlocked.
        item = self.items.get(key)
        if item is not None:
            item.set_geometry_locked(locked)
        self.update_layers()
        if self.current_key == key:
            self.update_inspector()
        self._update_document_chip()
        self.statusBar().showMessage(
            ('Locked' if locked else 'Unlocked') + f' {pretty_name(widget["name"])} '
            + ('(position and size protected)' if locked else '(drag and resize enabled)'))

    def update_layers(self):
        self.layers.blockSignals(True)
        self.layers.clear()
        # Components lists only editable widgets. UI/Background are managed in
        # Theme Settings -> Preview Composition. The imported legacy bitmap
        # osdWithFontBack (previously shown as "Optional Image") is preserved
        # byte-for-byte in the design/native file, but is NOT an editor layer:
        # it may be inactive or an unrelated stock bitmap (even wrong orientation).
        for widget in self.design['widgets']:
            key = widget['kind'] + ':' + widget['name']
            metric = metric_for_native_slot(widget['kind'], widget['name'])
            type_label = {'text': 'Text (User Defined)' if widget['name'].startswith('userDefine') else 'Text',
                          'bar': 'Bar', 'arc': 'Arc', 'custom': 'Text (User Defined)',
                          'static_text': 'Text (Static)', 'image': ('Icon' if widget.get('icon_pack_name') else 'Image'),
                          'card': 'Card'}.get(widget['kind'], widget['kind'])
            if widget['kind'] == 'static_text':
                content = widget.get('text', '')
                row_title = f'Text (Static): {content[:22]}' + ('…' if len(content)>22 else '')
            elif widget['kind'] == 'image' and widget.get('icon_pack_name'):
                row_title = f'Icon: {widget["icon_pack_name"].replace("-", " " ).title()}'
            elif widget['kind'] == 'text' and widget['name'].startswith('userDefine'):
                row_title = f'Text (User Defined) · {widget["name"]}'
            else:
                row_title = f'{pretty_name(metric)}  [{type_label}]'
            row = QListWidgetItem(f'{row_title}  ({widget["x"]}, {widget["y"]})')
            row.setData(Qt.UserRole, key)
            hidden = key in self._hidden_components
            row.setData(Qt.UserRole + 1, hidden)
            row.setData(Qt.UserRole + 2, bool(widget.get('locked', False)))
            if hidden:
                row.setForeground(QBrush(QColor('#7e8ba0')))
            row.setToolTip(
                ('Locked: click the padlock to unlock position and size. ' if widget.get('locked', False)
                 else 'Unlocked: click the padlock to protect position and size. ') +
                'Use the eye icon to toggle editor visibility. Locking affects editing only.')
            kind = widget['kind']
            row.setIcon(editor_icon(
                {'bar': 'layer_bar', 'arc': 'layer_arc', 'text': 'layer_text',
                 'custom': 'layer_text', 'static_text': 'layer_text', 'image': 'layer_image', 'card': 'layer_image'}.get(kind, 'layer_text'),
                {'bar': '#37ddca', 'arc': '#b98aff', 'text': '#ffbd6d',
                 'custom': '#ff8fb2', 'static_text': '#ff8fb2', 'image': '#93dffc', 'card': '#93dffc'}.get(kind, '#e0edff'), 'T'))
            row.setSizeHint(QSize(0, 31))
            self.layers.addItem(row)
        self.layers.blockSignals(False)
        self.components_counter.setText(f'{self.layers.count()} on canvas')
        if self.current_key:
            self._select_layer(self.current_key)
        elif self.selected_image_role:
            self._select_layer('layer:' + self.selected_image_role)
        self._sync_orientation_controls()
        self._update_clear_buttons()

    def update_inspector(self):
        widget = self.get_widget(self.current_key)
        self.x_spin.blockSignals(True)
        self.y_spin.blockSignals(True)
        self.x_spin.setEnabled(widget is not None)
        self.y_spin.setEnabled(widget is not None)
        self.kind_label.setText(pretty_name(widget['name'] if widget['kind'] == 'static_text' else metric_for_native_slot(widget['kind'], widget['name'])) if widget else ({'ui': 'UI Image', 'background': 'Background Image', 'overlay': 'Optional Image'}.get(self.selected_image_role, 'No component selected')))
        self.kind_label.setToolTip(self.kind_label.text())
        if widget:
            self.x_spin.setValue(widget['x'])
            self.y_spin.setValue(widget['y'])
        else:
            self.x_spin.setValue(0)
            self.y_spin.setValue(0)
        self.x_spin.blockSignals(False)
        self.y_spin.blockSignals(False)
        # Expose only visualization types backed by native slots for this sensor.
        self.type_combo.blockSignals(True)
        self.type_combo.clear()
        if widget:
            slots = available(self.design['orientation'])
            used = {w['kind'] + ':' + w['name'] for w in self.design['widgets']}
            current_choice = (widget['kind'], widget['name'])
            choices = ([current_choice] if widget['kind'] in ('custom','static_text','image','card')
                       else choices_for_widget(widget, slots))
            # Unusual existing native slots remain editable even when not
            # offered for creation by the original application's menu.
            if current_choice not in choices:
                choices.insert(0, current_choice)
            chosen_index = -1
            for kind, native_name in choices:
                key = kind + ':' + native_name
                if (kind, native_name) == current_choice or key not in used:
                    label = {'text':('Text (User Defined)' if native_name.startswith('userDefine') else 'Text'), 'bar':'Bar', 'arc':'Arc gauge',
                             'custom':'Text (User Defined)', 'static_text':'Text (Static)',
                             'image':('Icon' if widget.get('icon_pack_name') else 'Image'), 'card':'Card'}[kind]
                    self.type_combo.addItem(label, (kind, native_name))
                    if (kind, native_name) == current_choice:
                        chosen_index = self.type_combo.count() - 1
            self.type_combo.setCurrentIndex(chosen_index)
        self.type_combo.setEnabled(bool(widget and self.type_combo.count() > 0))
        self.type_combo.blockSignals(False)
        kind = widget['kind'] if widget else None
        metric_selected = bool(widget and kind == 'text'
                               and not str(widget['name']).startswith('userDefine'))
        for control in (self.preview_value_label, self.preview_value_edit,
                        self.preview_value_reset):
            control.setVisible(metric_selected)
        if metric_selected:
            name = widget['name']
            text = self.preview_samples.get(name, SAMPLES.get(name, '42'))
            self.preview_value_edit.blockSignals(True)
            self.preview_value_edit.setText('' if text is None else str(text))
            if name in ('Date', 'Time'):
                live = widget_preview_text(name, widget, self.preview_samples)
                self.preview_value_edit.setPlaceholderText(f'Live clock ({live})')
                self.preview_value_reset.setToolTip('Use the live clock in previews.')
            else:
                self.preview_value_edit.setPlaceholderText('Preview sample')
                self.preview_value_reset.setToolTip('Restore the default preview sample.')
            self.preview_value_edit.blockSignals(False)
        geometry_locked = bool(widget and widget.get('locked', False))
        self.properties_stack.setCurrentIndex(
            {'text': 0, 'custom': 0, 'static_text': 0, 'bar': 1, 'arc': 2, 'image': 3, 'card': 4}.get(kind, 0))
        self.properties_stack.setEnabled(widget is not None)
        self.properties_stack.setVisible(bool(widget and kind != 'bar'))
        self.native_date_title.setVisible(bool(widget and kind == 'text' and widget['name'] == 'Date'))
        self.native_date_form_widget.setVisible(bool(widget and kind == 'text' and widget['name'] == 'Date'))
        date_selected = bool(widget and kind == 'text' and widget['name'] == 'Date')
        for control, field in ((self.native_date_dx_spin,'native_date_dx'),
                               (self.native_date_dy_spin,'native_date_dy')):
            control.blockSignals(True)
            control.setValue(widget.get(field, 0) if date_selected else 0)
            control.blockSignals(False)
        self.custom_text_label.setVisible(kind in ('custom', 'static_text') or bool(widget and widget['name'].startswith('userDefine')))
        self.custom_text_edit.setVisible(kind in ('custom', 'static_text') or bool(widget and widget['name'].startswith('userDefine')))
        self.custom_text_edit.blockSignals(True)
        self.custom_text_edit.setText(widget.get('text','') if widget else '')
        self.custom_text_edit.blockSignals(False)
        static_selected = kind == 'static_text'
        self.static_z_label.setVisible(static_selected)
        self.static_z_spin.setVisible(static_selected)
        self.static_z_spin.blockSignals(True)
        self.static_z_spin.setValue(widget.get('z_index', 10) if widget else 10)
        self.static_z_spin.blockSignals(False)
        self.properties_stack.updateGeometry()
        self.font_spin.blockSignals(True)
        self.spacing_spin.blockSignals(True)
        effective_style = (self.items[self.current_key]._effective_data()
                           if widget and self.current_key in self.items else widget or {})
        current_font_size = effective_style.get('font_size', 18)
        self._select_native_font_size(current_font_size)
        self.font_spin.setValue(current_font_size)
        self.font_input_stack.setCurrentIndex(1 if kind == 'static_text' else 0)
        self.font_spin.setEnabled(bool(widget and not geometry_locked))
        self.native_font_combo.setEnabled(bool(widget and not geometry_locked))
        self.spacing_spin.setValue(effective_style.get('font_spacing', 0))
        self.spacing_spin.setEnabled(bool(widget and not geometry_locked))
        if widget and kind == 'text' and native_text_is_long(widget['name'], effective_style):
            self.spacing_spin.setToolTip(
                'Native long-string Text: the original data contains Spacing, but the '
                'current GDI+ preview does not use it. It is still saved in .data; '
                'do not expect a visual change here.')
        else:
            self.spacing_spin.setToolTip('Horizontal character spacing only; does not resize glyphs or shift the baseline.')
        self.font_spin.blockSignals(False)
        self.spacing_spin.blockSignals(False)
        self.text_color.set_color((self.items[self.current_key]._effective_data().get('color','#ffffff')
                                   if widget and self.current_key in self.items else '#ffffff'))
        self.arc_front_color.set_color((self.items[self.current_key]._effective_data().get('color','#38bdf8')
                                        if widget and self.current_key in self.items else '#38bdf8'))
        self.arc_back_color.set_color(widget.get('back_color','#000000') if widget else '#000000')
        self.arc_start.blockSignals(True)
        self.arc_subsection.blockSignals(True)
        self.arc_stroke.blockSignals(True)
        self.arc_start.setValue(widget.get('start_percentage',0) if widget else 0)
        self.arc_subsection.setChecked(widget.get('subsection',False) if widget else False)
        self.arc_stroke.setValue(widget.get('stroke',7) if widget else 7)
        self.arc_start.blockSignals(False)
        self.arc_subsection.blockSignals(False)
        self.arc_stroke.blockSignals(False)
        is_icon = bool(widget and kind == 'image' and widget.get('icon_pack_name'))
        self.image_pick.setText('Browse Icons…' if is_icon else 'Choose Image…')
        self.image_property_title.setText('Icon' if is_icon else 'Image')
        self.icon_color_label.setVisible(is_icon)
        self.icon_color.setVisible(is_icon)
        self.icon_color.set_color(widget.get('color', '#A5DD6E') if is_icon else '#A5DD6E')
        self.z_spin.blockSignals(True)
        self.z_spin.setValue(widget.get('z_index',10) if widget else 10)
        self.z_spin.blockSignals(False)
        self.card_z_spin.blockSignals(True)
        self.card_z_spin.setValue(widget.get('z_index', 10) if widget else 10)
        self.card_z_spin.blockSignals(False)
        self.card_background.set_color(widget.get('background_color', '#243447') if widget else '#243447')
        self.card_border.set_color(widget.get('border_color', '#6A91BD') if widget else '#6A91BD')
        for control, field, fallback in ((self.card_border_width, 'border_width', 1),
                                         (self.card_border_radius, 'border_radius', 12)):
            control.blockSignals(True)
            control.setValue(widget.get(field, fallback) if widget else fallback)
            control.blockSignals(False)
        width = height = 1
        if widget:
            if kind in ('text','custom','static_text'):
                item = self.items.get(self.current_key)
                if item:
                    rect = item.boundingRect()
                    width, height = max(1, round(rect.width())), max(1, round(rect.height()))
            elif kind == 'arc':
                width = height = widget.get('radius',85)
            else:
                width, height = widget.get('width',150), widget.get('height',13)
        for spin, value in ((self.size_a,width), (self.size_b,height)):
            spin.blockSignals(True)
            spin.setValue(min(480,max(1,int(value))))
            spin.setReadOnly(geometry_locked or kind in ('text','custom','static_text'))
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons if kind in ('text','custom','static_text')
                                  else QAbstractSpinBox.UpDownArrows)
            spin.setEnabled(widget is not None and not geometry_locked)
            spin.blockSignals(False)
        if kind in ('text','custom','static_text'):
            geometry_tooltip = 'Measured text bounds; font and content determine text size.'
        elif kind == 'arc':
            geometry_tooltip = 'Circular arc diameter. Width and Height stay equal; Stroke controls ring thickness.'
        else:
            geometry_tooltip = 'Width and Height in pixels.'
        self.size_a.setToolTip(geometry_tooltip)
        self.size_b.setToolTip(geometry_tooltip)
        self.x_spin.setEnabled(widget is not None and not geometry_locked)
        self.y_spin.setEnabled(widget is not None and not geometry_locked)
        can_duplicate = bool(widget and (
            kind in ('card', 'image', 'static_text') or
            (kind == 'text' and widget['name'].startswith('userDefine'))))
        self.duplicate_button.setVisible(can_duplicate)
        self.duplicate_button.setEnabled(can_duplicate)
        self._update_clear_buttons()

    def native_date_alignment_changed(self, *_):
        widget = self.get_widget(self.current_key)
        if widget is None or widget['kind'] != 'text' or widget['name'] != 'Date':
            return
        # Keep the JSON clean when the optional correction is disabled.
        for key, value in (('native_date_dx', self.native_date_dx_spin.value()),
                           ('native_date_dy', self.native_date_dy_spin.value())):
            if value:
                widget[key] = value
            else:
                widget.pop(key, None)
        self.statusBar().showMessage('Native Date export offset changed; Studio/device preview is unchanged.')

    def geometry_edited(self):
        widget = self.get_widget(self.current_key)
        if not widget or widget.get('locked', False):
            return
        if widget['kind'] == 'bar':
            widget['width'] = min(self.size_a.value(), 320)
            widget['height'] = min(self.size_b.value(), 128)
        elif widget['kind'] in ('image', 'card'):
            widget['width'] = self.size_a.value()
            widget['height'] = self.size_b.value()
            if widget['kind'] == 'image' and widget.get('icon_pack_name'):
                try:
                    widget['image_data'] = icon_png_base64(
                        widget['icon_pack_name'], widget.get('color', '#A5DD6E'),
                        widget['width'], widget['height'])
                except (ValueError, OSError):
                    # Embedded icon PNG remains usable even without library assets.
                    pass
        elif widget['kind'] == 'arc':
            # Native arcs are circles: the two visible dimensions edit the
            # same diameter (native archR), never a fictitious oval geometry.
            changed = self.sender()
            diameter = self.size_b.value() if changed is self.size_b else self.size_a.value()
            widget['radius'] = diameter
            other = self.size_a if changed is self.size_b else self.size_b
            other.blockSignals(True)
            other.setValue(diameter)
            other.blockSignals(False)
        else:
            return
        self.items[self.current_key].refresh_style()

    def card_style_edited(self, *_):
        widget = self.get_widget(self.current_key)
        if widget and widget['kind'] == 'card':
            widget['border_width'] = self.card_border_width.value()
            widget['border_radius'] = self.card_border_radius.value()
            self.items[self.current_key].refresh_style()

    def arc_stroke_edited(self, *_):
        widget = self.get_widget(self.current_key)
        if widget and widget['kind'] == 'arc':
            widget['stroke'] = self.arc_stroke.value()
            self.items[self.current_key].refresh_style()

    def properties_color_changed(self, target, color):
        widget = self.get_widget(self.current_key)
        if not widget:
            return
        if target in ('bar_front','bar_back'):
            if widget['kind'] != 'bar':
                return
            prefix = 'front' if target == 'bar_front' else 'back'
            self.bar_style[prefix+'_color'] = color
            self.bar_style[prefix+'_mode'] = 'color'
            self.application_preferences.setValue('bar/'+prefix+'_color', color)
            self.application_preferences.setValue('bar/'+prefix+'_mode', 'color')
            mode, _, _ = self.bar_style_controls[prefix]
            mode.blockSignals(True)
            mode.setCurrentIndex(max(0, mode.findData('color')))
            mode.blockSignals(False)
            self.update_bar_style_labels(prefix)
            self.repaint_bar_preview()
            return
        if widget['kind'] == 'card' and target in ('card_background', 'card_border'):
            widget['background_color' if target == 'card_background' else 'border_color'] = color
            self.items[self.current_key].refresh_style()
            self.scene.update()
            return
        if target == 'icon_color' and widget['kind'] == 'image' and widget.get('icon_pack_name'):
            try:
                image_data = icon_png_base64(
                    widget['icon_pack_name'], color, widget['width'], widget['height'])
            except Exception as exc:
                dialog_warning(self, 'Icon recolor failed', str(exc))
                self.icon_color.set_color(widget.get('color', '#A5DD6E'))
                return
            widget['color'] = color
            widget['image_data'] = image_data
            self.items[self.current_key].refresh_style()
            self.scene.update()
            return
        field = {'text': 'color', 'arc_front': 'color',
                 'arc_back': 'back_color'}.get(target)
        allowed = (widget['kind'] in ('text','custom','static_text') if target == 'text'
                   else widget['kind'] == 'arc')
        if field and allowed:
            widget[field] = color
            self.items[self.current_key].refresh_style()
            self.scene.update()

    def style_edited(self):
        widget = self.get_widget(self.current_key)
        if not widget or widget.get('locked', False) or widget['kind'] not in ('text', 'custom', 'static_text'):
            return
        item = self.items.get(self.current_key)
        if item is None:
            return
        previous = item._effective_data()
        if widget['kind'] == 'static_text':
            size = self.font_spin.value()
        else:
            size = self.native_font_combo.currentData()
            if size is None:
                return
            size = int(size)
        if (widget['kind'] == 'text' and int(previous.get('font_size', 18)) != size
                and not native_text_is_long(widget['name'], previous)):
            # Native short text also depends on fontType.W/H. Update both
            # from authentic stock font size anchors, preserving user spacing.
            width, height = native_short_glyph_size(size)
            widget['native_glyph_width'] = width
            widget['native_glyph_height'] = height
        widget['font_size'] = size
        widget['font_spacing'] = self.spacing_spin.value()
        if widget['kind'] != 'static_text' and size in EDITOR_FONT_SIZES:
            self._select_native_font_size(size)
        item.refresh_style()
        self.refresh_intrinsic_size()

    def refresh_intrinsic_size(self):
        """Keep read-only text Width/Height in sync after a font/text edit."""
        widget = self.get_widget(self.current_key)
        item = self.items.get(self.current_key)
        if not widget or not item or widget['kind'] not in ('text', 'custom', 'static_text'):
            return
        bounds = item.boundingRect()
        for spin, value in ((self.size_a, bounds.width()),
                            (self.size_b, bounds.height())):
            spin.blockSignals(True)
            spin.setValue(max(1, min(480, round(value))))
            spin.blockSignals(False)

    def arc_edited(self, *_):
        widget=self.get_widget(self.current_key)
        if widget and widget['kind']=='arc':
            widget['start_percentage']=self.arc_start.value()
            widget['subsection']=self.arc_subsection.isChecked()
            self.items[self.current_key].refresh_style()

    def position_edited(self):
        widget = self.get_widget(self.current_key)
        if widget and not widget.get('locked', False) and self.current_key in self.items:
            self.items[self.current_key].setPos(self.x_spin.value(), self.y_spin.value())
            self.update_layers()

    def remove_selected(self):
        """Delete whichever canvas object is selected, including raster layers."""
        if self.selected_image_role:
            role = self.selected_image_role
            self._hidden_components.discard('layer:' + role)
            self.selected_image_role = None
            if role == 'background':
                self.clear_background_image()
            elif role == 'ui':
                self.clear_ui_image()
            elif role == 'overlay':
                self.design['native_overlay_image'] = None
                self.refresh_all()
            self.statusBar().showMessage(f'Removed {role.title()} Image')
            return
        if not self.current_key:
            return
        key = self.current_key
        self._hidden_components.discard(key)
        self.design['widgets'] = [w for w in self.design['widgets'] if w['kind'] + ':' + w['name'] != key]
        self.scene.blockSignals(True)
        if key in self.items:
            self.scene.removeItem(self.items.pop(key))
        self.scene.blockSignals(False)
        self.current_key = None
        self.update_layers()
        self._refresh_toolbox_availability()
        self._filter_toolbox()
        self.update_inspector()
        self.statusBar().showMessage(f'Removed {key}')

    def _canvas_has_content(self):
        return bool(self.design and (self.design.get('widgets') or any(
            self.design.get(field) for field in
            ('background_image', 'native_osd_image', 'native_overlay_image'))))

    def _update_clear_buttons(self):
        has_selection = bool(self.current_key or self.selected_image_role)
        if hasattr(self, 'delete_canvas_button'):
            self.delete_canvas_button.setEnabled(has_selection)
        if hasattr(self, 'clear_all_button'):
            self.clear_all_button.setEnabled(self._canvas_has_content())

    def clear_all_canvas(self):
        """Clear visual content without destroying the imported native scaffold."""
        if not self._canvas_has_content():
            return
        choice = dialog_question(
            self, 'Clear Canvas',
            'Remove all widgets and image layers from the current canvas?\n\n'
            'This cannot be undone. Your saved files will not change until you save again.',
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if choice != QMessageBox.Yes:
            return
        self.design['widgets'] = []
        self._hidden_components.clear()
        self.design['background_image'] = None
        self.design['native_osd_image'] = None
        self.design['native_overlay_image'] = None
        self.selected_image_role = None
        self.current_key = None
        self.refresh_all()
        self.statusBar().showMessage('Canvas cleared')

    def update_background_swatch(self):
        color = QColor(self.design.get('background', '#101827'))
        if not color.isValid():
            color = QColor('#101827')
        if hasattr(self, 'bg_color_hex'):
            self.bg_color_hex.blockSignals(True)
            self.bg_color_hex.setText(color.name().upper())
            self.bg_color_hex.blockSignals(False)
        self.bg_button.setToolTip('Background color: ' + color.name().upper() + ' — click to change')
        self.bg_button.setStyleSheet(
            'QPushButton#ThemeBackgroundSwatch { background: %s; '
            'border: 1px solid #8892a6; border-radius: 6px; padding: 0px; }'
            'QPushButton#ThemeBackgroundSwatch:hover { border: 2px solid #e0b0ee; }' % color.name())

    def background_color_code_changed(self):
        proposed = self.bg_color_hex.text().strip()
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', proposed):
            self.update_background_swatch()
            return
        value = QColor(proposed).name()
        self.design['background'] = value
        if hasattr(self, 'canvas_background'):
            self.canvas_background.setBrush(QBrush(QColor(value)))
        self.update_background_swatch()

    def reset_background_color(self):
        self.design['background'] = '#101827'
        if hasattr(self, 'canvas_background'):
            self.canvas_background.setBrush(QBrush(QColor('#101827')))
        self.update_background_swatch()

    def pick_background(self):
        color = choose_theme_color(
            QColor(self.design['background']), self, 'Theme Background',
            allow_transparency=False)
        if color.isValid():
            self.design['background'] = color.name()
            self.canvas_background.setBrush(QBrush(color))
            self.update_background_swatch()

    def pick_background_image(self):
        path, _ = dialog_open_file(self, 'Choose background image', '', 'Images (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not path: return
        try:
            self.design['background_image'] = encode_exact_canvas_png(path, self.design['orientation'], 'Background image')
            self.refresh_all()
        except Exception as exc:
            dialog_warning(self, 'Image import failed', str(exc))

    def clear_background_image(self):
        self._hidden_components.discard('layer:background')
        self.design['background_image'] = None
        self.refresh_all()

    def pick_ui_image(self):
        path, _ = dialog_open_file(
            self, 'Choose UI image', '', 'Images (*.png *.jpg *.jpeg *.webp *.bmp)'
        )
        if not path:
            return
        try:
            self.design['native_osd_image'] = encode_exact_canvas_png(path, self.design['orientation'], 'UI image')
            self.native_image_mode.setCurrentIndex(2)  # Show both layers after replacement.
            self.refresh_all()
            self.statusBar().showMessage('UI Image updated. Save .data to export native theme changes.')
        except Exception as exc:
            dialog_warning(self, 'UI image import failed', str(exc))

    def clear_ui_image(self):
        # Do not discard the original NRBF image bytes. The native exporter
        # replaces osdImg with a transparent canvas when explicitly removed.
        if self.design.get('native_osd_image') is not None:
            self._hidden_components.discard('layer:ui')
            self.design['native_osd_image'] = None
            self.refresh_all()
            self.statusBar().showMessage('UI image cleared. The original theme remains unchanged until saved.')

    def pick_widget_icon(self):
        widget = self.get_widget(self.current_key)
        if not widget or widget['kind'] != 'image' or not widget.get('icon_pack_name'):
            return
        try:
            browser = IconBrowserDialog(color=widget.get('color', '#A5DD6E'),
                                        current=widget['icon_pack_name'], parent=self)
            if browser.exec() != QDialog.Accepted or not browser.choice:
                return
            encoded = icon_png_base64(browser.choice, widget.get('color', '#A5DD6E'),
                                      widget.get('width', 28), widget.get('height', 28))
        except Exception as exc:
            dialog_warning(self, 'Icon browser failed', str(exc))
            return
        widget['icon_pack_name'] = browser.choice
        widget['image_data'] = encoded
        self.items[self.current_key].refresh_style()
        self.update_layers()
        self.statusBar().showMessage(f'Icon changed to {browser.choice}.')

    def pick_widget_image(self):
        widget = self.get_widget(self.current_key)
        if not widget or widget['kind'] != 'image': return
        if widget.get('icon_pack_name'):
            self.pick_widget_icon()
            return
        path, _ = dialog_open_file(self, 'Choose image', '', 'Images (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not path: return
        try:
            widget['image_data'] = encode_png_image(path)
            self.items[self.current_key].refresh_style()
        except Exception as exc:
            dialog_warning(self, 'Image import failed', str(exc))

    def custom_text_changed(self, text):
        widget = self.get_widget(self.current_key)
        if widget and (widget['kind'] in ('custom','static_text') or widget['name'].startswith('userDefine')):
            widget['text'] = text
            self.items[self.current_key].refresh_style()
            self.refresh_intrinsic_size()
            self.update_layers()

    def z_edited(self, z):
        widget = self.get_widget(self.current_key)
        if widget:
            widget['z_index'] = z
            self.items[self.current_key].setZValue(
                common_image_scene_z(z) if widget['kind'] in ('image', 'card', 'static_text') else z)

    def render_device_preview(self) -> QImage:
        """Capture the existing native canvas, NOT the zoomed editor viewport.

        Suppress UI-only decorations without changing selection, design, zoom,
        position, source bitmaps, brightness setting, or native exporter state.
        Returns a detached, pixel-exact screenshot at the design orientation.
        """
        if self.design is None:
            raise ValueError('No theme is open')
        width, height = ((480, 320) if self.design['orientation'] == 'landscape'
                         else (320, 480))
        capture = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        capture.fill(QColor('#000000'))
        painter = QPainter(capture)
        previous_capture = WidgetItem._device_capture_active
        border_visible = self.canvas_border.isVisible()
        dim_visible = self.brightness_overlay.isVisible()
        # Qt's standard QGraphicsPixmapItem draws a built-in selection border;
        # deselect image layers only during capture, preserving UI selection.
        selected_images = [image for image in self.image_items_by_role.values() if image.isSelected()]
        previous_blocked = self.scene.blockSignals(True)
        try:
            for image in selected_images:
                image.setSelected(False)
            WidgetItem._device_capture_active = True
            self.canvas_border.setVisible(False)
            self.brightness_overlay.setVisible(False)  # Optical dimming is not image content.
            self.scene.render(painter, QRectF(0, 0, width, height),
                              QRectF(0, 0, width, height), Qt.IgnoreAspectRatio)
        finally:
            painter.end()
            self.canvas_border.setVisible(border_visible)
            self.brightness_overlay.setVisible(dim_visible)
            WidgetItem._device_capture_active = previous_capture
            for image in selected_images:
                image.setSelected(True)
            self.scene.blockSignals(previous_blocked)
        return capture

    def preview_on_device(self):
        """User-invoked serial preview of this editor's real scene.

        No .data writes and no automatic serial connections. Open the dialog
        modelessly so the user can edit and refresh the pending preview.
        """
        try:
            from reva_preview.qt_dialog import DevicePreviewDialog
            current = self.render_device_preview()
            dialog = self._device_preview_dialog
            if dialog is not None and dialog.isVisible():
                dialog.set_brightness(self.brightness_slider.value())
                dialog.set_qimage(current)
                dialog.raise_()
                dialog.activateWindow()
                return
            dialog = DevicePreviewDialog(
                parent=self, editor_frame_provider=self.render_device_preview,
                brightness_value=self.brightness_slider.value())
            dialog.brightness_changed.connect(self.brightness_slider.setValue)
            self.brightness_slider.valueChanged.connect(dialog.set_brightness)
            dialog.set_qimage(current)
            self._device_preview_dialog = dialog
            dialog.finished.connect(lambda _result, d=dialog: self._clear_device_dialog(d))
            dialog.show()
            self.statusBar().showMessage('Theme Preview opened. Select a COM port to connect.')
        except Exception as exc:
            dialog_warning(self, 'Device preview unavailable', str(exc))

    def _clear_device_dialog(self, dialog):
        if self._device_preview_dialog is dialog:
            self._device_preview_dialog = None

    def closeEvent(self, event):
        # A live modeless preview owns a serial worker QThread. Never destroy
        # the parent window (and its QThread) before the device has closed.
        dialog = self._device_preview_dialog
        if dialog is not None and dialog.thread.isRunning():
            dialog.close()
            event.ignore()
            self.statusBar().showMessage('Closing device preview; exit Studio again after it disconnects.')
            return
        if not self._confirm_save_before_replacing():
            event.ignore()
            return
        super().closeEvent(event)

    def native_theme_directory(self):
        # Prefer the installed stock app for native .data actions only.
        # Never assume Program Files is writable; Qt will handle permissions.
        if self.themes_directory and self.themes_directory.is_dir():
            return str(self.themes_directory)
        preferred=pathlib.Path(r'C:\Program Files\Turing Smart Screen\config')
        if preferred.is_dir():return str(preferred)
        alternate=pathlib.Path(r'C:\Program Files (x86)\Turing Smart Screen\config')
        if alternate.is_dir():return str(alternate)
        return str(pathlib.Path.home() / 'Documents') if (pathlib.Path.home() / 'Documents').is_dir() else str(pathlib.Path.home())

    def open_native(self):
        path, _ = dialog_open_file(self, 'Open .data theme file', self.native_theme_directory(), 'Native Turing theme (*.data)')
        if not path or not self._confirm_save_before_replacing(): return
        try:
            design=load_native(pathlib.Path(path).read_bytes())
            self.design=design
            self._hidden_components.clear()
            self.project_path=None
            self.native_theme_path=pathlib.Path(path)
            self.refresh_all()
            self._mark_clean()
            self.statusBar().showMessage('Imported native theme: '+path)
        except Exception as exc:
            dialog_error(self, 'Native theme import failed', str(exc))

    def open_project(self):
        path, _ = dialog_open_file(self, 'Open theme design', '', 'JSON designs (*.json)')
        if not path or not self._confirm_save_before_replacing(): return
        try:
            design = json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
            validate_design(design)
            # Older Studio projects stored Common Text as preview-only objects.
            # Convert these to real native slots without discarding user edits.
            # An over-capacity project remains openable so extra texts can be
            # deleted before the exporter enforces the screen's slot limit.
            design = upgrade_common_texts(design, strict=False)
            validate_project_widget_slots(design, available(design['orientation']))
            self.design = design
            self._hidden_components.clear()
            self.project_path = pathlib.Path(path)
            self.native_theme_path = None
            self.refresh_all()
            self._mark_clean()
            self.statusBar().showMessage('Opened ' + path)
        except Exception as exc:
            dialog_error(self, 'Unable to open project', str(exc))

    def save_project(self, as_new=False):
        try:
            validate_design(self.design)
            validate_project_widget_slots(self.design, available(self.design['orientation']))
            target = self.project_path
            if as_new or target is None:
                path, _ = dialog_save_file(self, 'Save editable project',
                                           'my_theme.json', 'JSON designs (*.json)')
                if not path:
                    return False
                target = pathlib.Path(path)
            # Keep the existing file intact if writing or validation fails.
            import os, tempfile
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                        prefix='.turing-json-', suffix='.tmp', dir=str(target.parent),
                        delete=False) as handle:
                    temporary = pathlib.Path(handle.name)
                    json.dump(self.design, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                temporary.replace(target)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self.project_path = target
            self._mark_clean()
            self.statusBar().showMessage('Saved ' + str(target))
            return True
        except Exception as exc:
            dialog_error(self, 'Save failed', str(exc))
            return False

    def export_native(self):
        path, _ = dialog_save_file(self, 'Save .data theme file', str(pathlib.Path(self.native_theme_directory()) / 'my_theme.data'), 'Native Turing themes (*.data)', confirm_replace=False)
        if not path: return False
        try:
            dest = pathlib.Path(path)
            if dest.exists():
                answer = dialog_question(self, 'Overwrite?', 'This .data file already exists. Replace it?')
                if answer != QMessageBox.Yes: return False
            # Legacy Common Text is bound to native userDefine slots by the
            # exporter. Do not interrupt saving with preview-only warnings.
            result, report = export_v38(self.design)
            if report.get('warnings'):
                choice=dialog_question(self, 'Native export limitations',
                    '\n'.join(report['warnings'][:8])+'\n\nSave the file anyway?',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if choice != QMessageBox.Yes:return False
            # Build and validate fully before touching the destination file.
            # Atomic replacement avoids leaving a truncated .data on disk.
            import os, tempfile
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='wb', prefix='.turing-v39-',
                                                 suffix='.tmp', dir=str(dest.parent), delete=False) as handle:
                    temporary = pathlib.Path(handle.name)
                    handle.write(result)
                    handle.flush()
                    os.fsync(handle.fileno())
                temporary.replace(dest)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self.native_theme_path = dest
            # A native .data cannot restore individual Common editor objects;
            # those projects remain dirty until saved as JSON.
            if not self.project_path and not any(
                    w['kind'] in ('card', 'image', 'static_text') or w.get('locked', False)
                    for w in self.design['widgets']):
                # A geometry lock is JSON-only editor metadata; exporting .data
                # must not mark that unsaved lock state as safely persisted.
                self._mark_clean()
            else:
                self._update_document_chip()
            dialog_information(self, 'Theme saved', 'Theme saved successfully.')
            self.statusBar().showMessage('Exported native theme: ' + str(dest))
            return True
        except Exception as exc:
            dialog_error(self, 'Native export failed', str(exc))
            return False


def request_dark_windows_titlebar(window):
    """Use the native Windows title bar, but match the editor's dark chrome.

    Unsupported Windows versions simply retain their normal title bar.
    """
    if sys.platform != 'win32':
        return
    try:
        from ctypes import byref, c_int, windll
        enabled = c_int(1)
        for attribute in (20, 19):
            if windll.dwmapi.DwmSetWindowAttribute(
                    int(window.winId()), attribute, byref(enabled), 4) == 0:
                break
    except (AttributeError, OSError, ValueError):
        pass


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    window = Studio()
    window.show()
    request_dark_windows_titlebar(window)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
