"""Stable color selection UI for Turing Theme Studio.

Uses public Qt controls rather than changing the private QColorDialog widget tree.
Sections: Basic colors + eyedropper/transparent + hue/sat selection;
HSV/RGB/Alpha/HTML inputs; Custom colors. No selected-color preview bars.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QPoint, QSettings, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPen, QPalette)
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QAbstractSpinBox,
                               QMessageBox, QPushButton, QSpinBox, QStyleFactory,
                               QVBoxLayout, QWidget, QSizePolicy)


# QColorDialog's standard color grid, retained as 8 columns and 6 rows.
BASIC_COLORS = (
    '#000000', '#800000', '#008000', '#808000', '#000080', '#800080', '#008080', '#C0C0C0',
    '#808080', '#FF0000', '#00FF00', '#FFFF00', '#0000FF', '#FF00FF', '#00FFFF', '#FFFFFF',
    '#800000', '#A52A2A', '#008000', '#D2691E', '#228B22', '#9ACD32', '#00FF7F', '#ADFF2F',
    '#000080', '#8B008B', '#4169E1', '#9370DB', '#00BFFF', '#87CEFA', '#40E0D0', '#AFEEEE',
    '#4B0082', '#8B0000', '#BDB76B', '#FF4500', '#006400', '#FFA500', '#7CFC00', '#FFFF00',
    '#9400D3', '#FF1493', '#6A5ACD', '#FF69B4', '#4682B4', '#98FB98', '#7FFFD4', '#FFFFFF',
)


def _hsv(color: QColor):
    h, s, v, _ = color.getHsv()
    return (max(0, h), s, v)


class HueSatPlane(QWidget):
    hueSatChanged = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(230, 202)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        self.hue = 0
        self.saturation = 255
        self.value = 255
        self._image = None
        self._last_value = None

    def set_hsv(self, h, s, v):
        if self.value != v:
            self._image = None
        self.hue = h
        self.saturation = s
        self.value = v
        self.update()

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if self._image is None or self._image.size().width() != w or self._last_value != self.value:
            image = QImage(w, h, QImage.Format_RGB32)
            for yy in range(h):
                sat = round(255 * (1 - yy / max(1, h - 1)))
                for xx in range(w):
                    hue = round(359 * xx / max(1, w - 1))
                    image.setPixelColor(xx, yy, QColor.fromHsv(hue, sat, self.value))
            self._image = image
            self._last_value = self.value
        p = QPainter(self)
        p.drawImage(0, 0, self._image)
        x = round(self.hue * (w - 1) / 359)
        y = round((255 - self.saturation) * (h - 1) / 255)
        p.setPen(QPen(QColor('#000000'), 2))
        p.drawLine(x - 9, y, x + 9, y)
        p.drawLine(x, y - 9, x, y + 9)
        p.setPen(QPen(QColor('#FFFFFF'), 1))
        p.drawEllipse(QPoint(x, y), 5, 5)
        p.end()

    def _choose_at(self, position):
        x = max(0, min(self.width() - 1, position.x()))
        y = max(0, min(self.height() - 1, position.y()))
        self.hueSatChanged.emit(round(359 * x / max(1, self.width() - 1)),
                                round(255 * (1 - y / max(1, self.height() - 1))))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._choose_at(event.position().toPoint())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._choose_at(event.position().toPoint())

    def keyPressEvent(self, event):
        delta = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                 Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}.get(event.key())
        if delta:
            self.hueSatChanged.emit((self.hue + delta[0]) % 360,
                                    max(0, min(255, self.saturation + delta[1])))
        else:
            super().keyPressEvent(event)


class ValueStrip(QWidget):
    valueChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 202)
        self.setCursor(Qt.CrossCursor)
        self.hue = 0
        self.saturation = 255
        self.value = 255

    def set_hsv(self, hue, saturation, value):
        self.hue, self.saturation, self.value = hue, saturation, value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        gradient = QLinearGradient(0, 0, 0, self.height() - 1)
        gradient.setColorAt(0, QColor.fromHsv(self.hue, self.saturation, 255))
        gradient.setColorAt(1, QColor.fromHsv(self.hue, self.saturation, 0))
        painter.fillRect(self.rect(), gradient)
        y = round((255 - self.value) * (self.height() - 1) / 255)
        painter.setPen(QPen(QColor('#FFFFFF'), 2))
        painter.drawLine(0, y, self.width() - 1, y)
        painter.setPen(QPen(QColor('#111827'), 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()

    def _choose(self, pos):
        y = max(0, min(self.height()-1, pos.y()))
        self.valueChanged.emit(round(255 * (1 - y / max(1, self.height()-1))))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._choose(event.position().toPoint())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._choose(event.position().toPoint())


class ScreenSampleOverlay(QWidget):
    picked = Signal(QColor)
    cancelled = Signal()

    def __init__(self, screen, snapshot):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._snapshot = snapshot
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip('Click to sample a screen color; press Esc to cancel')

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._snapshot, self._snapshot.rect())
        p.end()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            self.cancelled.emit()
            return
        image = self._snapshot.toImage()
        # The screenshot may have more physical pixels than logical screen
        # coordinates on high-DPI Windows displays.
        x = round(event.position().x() * image.width() / max(1, self.width()))
        y = round(event.position().y() * image.height() / max(1, self.height()))
        x = max(0, min(image.width()-1, x))
        y = max(0, min(image.height()-1, y))
        self.picked.emit(image.pixelColor(x, y))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
        else:
            super().keyPressEvent(event)


class ThemeColorDialog(QDialog):
    """Color chooser with deterministic sections, no private QColorDialog widgets."""

    def __init__(self, initial: QColor, parent=None, title='Choose Color', *, allow_transparency=True):
        super().__init__(parent)
        self.setObjectName('ThemeColorDialog')
        self.setWindowTitle(title)
        self.setModal(True)
        self.allow_transparency = bool(allow_transparency)
        self._color = QColor(initial) if initial.isValid() else QColor('#000000')
        if not allow_transparency:
            self._color.setAlpha(255)
        self._hue, self._sat, self._val = _hsv(self._color)
        self._updating = False
        self._screen_overlays = []
        self._settings = QSettings('TuringThemeStudio', 'ThemeStudio')
        stored = self._settings.value('color_picker/custom_colors', [])
        self._custom_colors = (list(stored) if isinstance(stored, (list, tuple)) else [])[:16]
        self._custom_colors = [c if QColor(c).isValid() else '#FFFFFF' for c in self._custom_colors]
        self._custom_colors += ['#FFFFFF'] * (16 - len(self._custom_colors))
        self._next_custom = int(self._settings.value('color_picker/next_custom', 0)) % 16
        self._apply_style()
        self._build_ui()
        self._sync_controls()
        self.setMinimumWidth(615)
        self.adjustSize()

    def _apply_style(self):
        fusion = QStyleFactory.create('Fusion')
        if fusion is not None:
            self.setStyle(fusion)
        palette = self.palette()
        palette.setColor(QPalette.Window, QColor('#1a1e2b'))
        palette.setColor(QPalette.WindowText, QColor('#f2f2fc'))
        palette.setColor(QPalette.Base, QColor('#242a3b'))
        palette.setColor(QPalette.Text, QColor('#f5f4ff'))
        palette.setColor(QPalette.Button, QColor('#303748'))
        palette.setColor(QPalette.ButtonText, QColor('#f0f3ff'))
        palette.setColor(QPalette.Highlight, QColor('#665084'))
        palette.setColor(QPalette.HighlightedText, QColor('#ffffff'))
        self.setPalette(palette)
        # Reuse the same bundled up/down chevrons as the main Properties pane.
        # Use absolute, slash-normalized paths so the portable Windows release
        # does not depend on the process's current working directory.
        icons = Path(__file__).resolve().parent / 'assets' / 'ui_icons'
        up_arrow = (icons / 'property_spin_up.png').as_posix()
        down_arrow = (icons / 'property_spin_down.png').as_posix()
        self.setStyleSheet('''
            QDialog#ThemeColorDialog {background: #1a1e2b; color: #f5f4ff;}
            QLabel {color: #e7e8f5; background: transparent;}
            QSpinBox, QLineEdit {color: #f5f4ff; background: #242a3b;
                border: 1px solid #596078; border-radius: 6px;
                padding: 3px 8px; min-height: 23px;}
            QSpinBox:focus, QLineEdit:focus {border-color: #32cdc6;}
            /* Explicit spinner buttons are needed with the dark stylesheet;
               otherwise the platform-native arrow artwork can disappear. */
            QSpinBox#ThemeColorSpinBox {
                padding: 3px 22px 3px 7px;
                min-height: 23px;
            }
            QSpinBox#ThemeColorSpinBox::up-button {
                subcontrol-origin: border; subcontrol-position: top right;
                width: 18px; height: 14px; background: #32364a;
                border: none; border-left: 1px solid #555a70;
                border-top-right-radius: 5px;
            }
            QSpinBox#ThemeColorSpinBox::down-button {
                subcontrol-origin: border; subcontrol-position: bottom right;
                width: 18px; height: 14px; background: #32364a;
                border: none; border-left: 1px solid #555a70;
                border-bottom-right-radius: 5px;
            }
            QSpinBox#ThemeColorSpinBox::up-button:hover,
            QSpinBox#ThemeColorSpinBox::down-button:hover {
                background: #514266;
            }
            QSpinBox#ThemeColorSpinBox::up-arrow {
                image: url("__UP_ARROW__"); width: 12px; height: 10px;
            }
            QSpinBox#ThemeColorSpinBox::down-arrow {
                image: url("__DOWN_ARROW__"); width: 12px; height: 10px;
            }
            QPushButton {background: #303748; color: #f0f3ff;
                border: 1px solid #5b6277; border-radius: 6px;
                padding: 5px 12px; font-weight: 600;}
            QPushButton:hover {background: #41465d; border-color: #42ccc6;}
            QPushButton:pressed {background: #264f58;}
        '''.replace('__UP_ARROW__', up_arrow).replace('__DOWN_ARROW__', down_arrow))

    @staticmethod
    def _divider():
        rule = QFrame()
        rule.setFrameShape(QFrame.HLine)
        rule.setFixedHeight(1)
        rule.setStyleSheet('QFrame {background: #4a5065; border: 0px;}')
        return rule

    def _swatch(self, hex_color, callback, *, stretch=False):
        button = QPushButton('')
        if stretch:
            # Fill the action-row width instead of leaving a blank strip
            # between the last palette column and the color selector.
            button.setFixedHeight(19)
            button.setMinimumWidth(22)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            button.setFixedSize(22, 19)
        button.setAutoDefault(False)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(str(hex_color).upper())
        button.clicked.connect(callback)
        return button

    def _paint_swatch(self, button, color, selected=False):
        background = QColor(color)
        # Alpha-aware swatches use a checkerboard SVG-free icon? A solid cell
        # represents the color itself, never a separate selected-color preview.
        rgb = background.name(QColor.HexRgb)
        button.setStyleSheet('QPushButton {background: ' + rgb + '; padding: 0px; '
                             + ('border: 2px solid #4ee6db;' if selected else
                                'border: 1px solid #8a91a1;')
                             + 'border-radius: 1px; min-height: 0px;}')

    def _make_palette(self, colors, callback, columns=8, *, stretch=False):
        wrapper = QWidget()
        grid = QGridLayout(wrapper)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(5)
        buttons = []
        for index, value in enumerate(colors):
            swatch = self._swatch(value, lambda _, i=index: callback(i), stretch=stretch)
            grid.addWidget(swatch, index // columns, index % columns)
            buttons.append(swatch)
        if stretch:
            for i in range(columns):
                grid.setColumnStretch(i, 1)
            wrapper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        return wrapper, buttons

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(15, 13, 15, 13)
        outer.setSpacing(9)
        top = QHBoxLayout()
        # Keep a visible boundary between Basic colors and Select color.
        # The former zero-spacing layout let the swatches touch the spectrum.
        top.setSpacing(16)
        basic = QVBoxLayout()
        basic.setSpacing(9)
        title = QLabel('Basic colors')
        basic.addWidget(title)
        standard, self._basic_buttons = self._make_palette(
            BASIC_COLORS,
            lambda i: self._select_color(QColor(BASIC_COLORS[i]), from_picker=True),
            stretch=True)
        # The eight columns retain a consistent size on Windows regardless
        # of the available width or Qt's layout stretch distribution.
        standard.setFixedWidth(290)
        basic.addWidget(standard)
        if self.allow_transparency:
            actions = QHBoxLayout()
            actions.setContentsMargins(0, 0, 0, 0)
            actions.addStretch(1)
            self.transparent = QPushButton('Transparent')
            self.transparent.setObjectName('TransparentColorButton')
            self.transparent.setFixedSize(145, 30)
            self.transparent.clicked.connect(self._transparent_and_accept)
            actions.addWidget(self.transparent)
            actions.addStretch(1)
            basic.addLayout(actions)
        basic.addStretch()
        top.addLayout(basic)
        spectrum = QVBoxLayout()
        spectrum.setContentsMargins(0, 0, 0, 0)
        spectrum.addWidget(QLabel('Select color'))
        plane_strip = QHBoxLayout()
        plane_strip.setSpacing(9)
        self.plane = HueSatPlane()
        self.strip = ValueStrip()
        self.plane.hueSatChanged.connect(self._plane_changed)
        self.strip.valueChanged.connect(self._value_changed)
        plane_strip.addWidget(self.plane)
        plane_strip.addWidget(self.strip)
        spectrum.addLayout(plane_strip)
        top.addLayout(spectrum)
        top.addStretch()
        outer.addLayout(top)

        outer.addWidget(self._divider())
        controls = QHBoxLayout()
        controls.setSpacing(0)
        left = QGridLayout()
        right = QGridLayout()
        left.setContentsMargins(0, 0, 0, 0)
        right.setContentsMargins(0, 0, 0, 0)
        left.setHorizontalSpacing(5)
        right.setHorizontalSpacing(5)
        left.setVerticalSpacing(4)
        right.setVerticalSpacing(4)
        self._spins = {}
        specs = (('Hue', 0, 359), ('Sat', 0, 255), ('Val', 0, 255),
                 ('Red', 0, 255), ('Green', 0, 255), ('Blue', 0, 255),
                 ('Alpha', 0, 255))
        for key, low, high in specs:
            input_widget = QSpinBox()
            input_widget.setRange(low, high)
            input_widget.setFixedWidth(88)
            input_widget.setObjectName('ThemeColorSpinBox')
            input_widget.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
            # Do not reset a spin box on each keystroke while the user is
            # typing a number. Commit on Enter/focus loss/spin arrows.
            input_widget.setKeyboardTracking(False)
            input_widget.setAccessibleName(key)
            input_widget.valueChanged.connect(
                lambda value, name=key: self._input_changed(name, value))
            self._spins[key] = input_widget
        for i, key in enumerate(('Hue', 'Sat', 'Val')):
            left.addWidget(QLabel(key + ':'), i, 0)
            left.addWidget(self._spins[key], i, 1)
        for i, key in enumerate(('Red', 'Green', 'Blue', 'Alpha')):
            right.addWidget(QLabel(('Alpha channel' if key == 'Alpha' else key) + ':'), i, 0)
            right.addWidget(self._spins[key], i, 1)
        self.hex = QLineEdit()
        self.hex.setMaxLength(9)
        # Match the width and right edge of Hue/Sat/Val inputs above it.
        self.hex.setFixedWidth(self._spins['Hue'].width())
        self.hex.setAccessibleName('HTML color')
        self.hex.setToolTip('Enter #RRGGBB or #AARRGGBB')
        self.hex.setPlaceholderText('#RRGGBB or #AARRGGBB')
        self.hex.editingFinished.connect(self._hex_changed)
        left.addWidget(QLabel('HTML:'), 3, 0)
        left.addWidget(self.hex, 3, 1)
        if not self.allow_transparency:
            right.itemAtPosition(3, 0).widget().hide()
            self._spins['Alpha'].hide()
        controls.addLayout(left)
        controls.addSpacing(16)
        controls.addLayout(right)
        controls.addStretch(1)
        outer.addLayout(controls)
        outer.addWidget(self._divider())

        outer.addWidget(QLabel('Custom colors'))
        custom_area, self._custom_buttons = self._make_palette(
            self._custom_colors,
            lambda i: self._select_color(QColor(self._custom_colors[i]), from_picker=True))
        outer.addWidget(custom_area, alignment=Qt.AlignLeft)
        self.add_custom_button = QPushButton('Add to Custom Colors')
        self.add_custom_button.setFixedSize(210, 32)
        self.add_custom_button.clicked.connect(self._add_custom)
        # All three actions occupy the SAME ROW and share the same height.
        # This avoids leaving OK/Cancel on a lower, disconnected footer row.
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        action_row.addWidget(self.add_custom_button)
        action_row.addStretch(1)
        footer = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        for role in (QDialogButtonBox.StandardButton.Ok, QDialogButtonBox.StandardButton.Cancel):
            footer.button(role).setFixedHeight(32)
        footer.accepted.connect(self._accept)
        footer.rejected.connect(self.reject)
        action_row.addWidget(footer)
        outer.addLayout(action_row)

    def _sync_controls(self):
        self._updating = True
        h, s, v = self._hue, self._sat, self._val
        values = {'Hue': h, 'Sat': s, 'Val': v,
                  'Red': self._color.red(), 'Green': self._color.green(),
                  'Blue': self._color.blue(), 'Alpha': self._color.alpha()}
        for name, val in values.items():
            self._spins[name].setValue(val)
        self.hex.setText(self._color.name(QColor.HexArgb if self._color.alpha() != 255
                                           else QColor.HexRgb).upper())
        self.plane.set_hsv(h, s, v)
        self.strip.set_hsv(h, s, v)
        for button, swatch in zip(self._basic_buttons, BASIC_COLORS):
            self._paint_swatch(button, swatch, self._color.alpha() == 255 and
                               self._color.rgb() == QColor(swatch).rgb())
        for button, swatch in zip(self._custom_buttons, self._custom_colors):
            self._paint_swatch(button, swatch, self._color == QColor(swatch))
            button.setToolTip(swatch.upper())
        self._updating = False

    def _select_color(self, selected: QColor, *, from_picker=False, explicit_alpha=False, hsv=None):
        if not selected.isValid():
            return
        color = QColor(selected)
        if not self.allow_transparency:
            color.setAlpha(255)
        elif from_picker:
            # Picking any RGB color after Transparent must restore opacity,
            # including picking the same RGB value. Preserve intermediate
            # manually chosen alpha 1..254.
            color.setAlpha(255 if self._color.alpha() == 0 else self._color.alpha())
        elif not explicit_alpha:
            color.setAlpha(255 if self._color.alpha() == 0 else self._color.alpha())
        self._color = color
        if hsv is not None:
            self._hue, self._sat, self._val = hsv
        else:
            self._hue, self._sat, self._val = _hsv(color)
        self._sync_controls()

    def _plane_changed(self, hue, saturation):
        v = self._val
        self._select_color(QColor.fromHsv(hue, saturation, v), from_picker=True,
                           hsv=(hue, saturation, v))

    def _value_changed(self, value):
        h, s = self._hue, self._sat
        self._select_color(QColor.fromHsv(h, s, value), from_picker=True,
                           hsv=(h, s, value))

    def _input_changed(self, name, value):
        if self._updating:
            return
        if name == 'Alpha':
            new = QColor(self._color)
            new.setAlpha(value)
            self._select_color(new, explicit_alpha=True,
                               hsv=(self._hue, self._sat, self._val))
        elif name in ('Hue', 'Sat', 'Val'):
            vals = {'Hue': self._hue, 'Sat': self._sat, 'Val': self._val}
            vals[name] = value
            h, s, v = vals['Hue'], vals['Sat'], vals['Val']
            self._select_color(QColor.fromHsv(h, s, v), hsv=(h, s, v))
        else:
            vals = {'Red': self._color.red(), 'Green': self._color.green(),
                    'Blue': self._color.blue()}
            vals[name] = value
            self._select_color(QColor(vals['Red'], vals['Green'], vals['Blue']))

    def _hex_changed(self):
        raw = self.hex.text().strip()
        value = QColor(raw)
        if value.isValid() and len(raw) in (7, 9) and raw.startswith('#'):
            self._select_color(value, explicit_alpha=(len(raw) == 9))
        else:
            self._sync_controls()

    def _add_custom(self):
        index = self._next_custom
        self._custom_colors[index] = self._color.name(
            QColor.HexArgb if self._color.alpha() != 255 else QColor.HexRgb).upper()
        self._next_custom = (index + 1) % 16
        self._settings.setValue('color_picker/custom_colors', self._custom_colors)
        self._settings.setValue('color_picker/next_custom', self._next_custom)
        self._sync_controls()

    def _transparent_and_accept(self):
        self._color = QColor(0, 0, 0, 0)
        self.accept()

    def selectedColor(self):
        return QColor(self._color)

    def _accept(self):
        if self.hex.isModified():
            self._hex_changed()
        self.accept()

    def _clear_overlays(self):
        for overlay in self._screen_overlays:
            overlay.close()
            overlay.deleteLater()
        self._screen_overlays = []

    def _end_screen_pick(self, color=None):
        self._clear_overlays()
        self.show()
        self.raise_()
        self.activateWindow()
        if isinstance(color, QColor) and color.isValid():
            self._select_color(color, from_picker=True)

    def _start_screen_pick(self):
        self.hide()
        QTimer.singleShot(80, self._capture_desktop)

    def _capture_desktop(self):
        QApplication.processEvents()
        try:
            for screen in QGuiApplication.screens():
                shot = screen.grabWindow(0)
                if shot.isNull():
                    continue
                overlay = ScreenSampleOverlay(screen, shot)
                overlay.picked.connect(self._end_screen_pick)
                overlay.cancelled.connect(self._end_screen_pick)
                self._screen_overlays.append(overlay)
                overlay.show()
            if not self._screen_overlays:
                self._end_screen_pick()
                QMessageBox.warning(self, 'Pick Screen Color',
                                    'Could not capture the desktop for color picking.')
            else:
                cursor_screen = QGuiApplication.screenAt(QCursor.pos())
                for overlay in self._screen_overlays:
                    if cursor_screen and overlay.geometry() == cursor_screen.geometry():
                        overlay.raise_()
                        overlay.activateWindow()
                        overlay.setFocus()
                        break
        except Exception as exc:
            self._end_screen_pick()
            QMessageBox.warning(self, 'Pick Screen Color', str(exc))

    def reject(self):
        self._clear_overlays()
        super().reject()

    def closeEvent(self, event):
        self._clear_overlays()
        super().closeEvent(event)
