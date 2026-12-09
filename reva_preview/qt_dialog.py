"""Theme Preview window for the Turing 3.5-inch serial display.

The preview consumes the editor's existing rendered canvas and keeps all
hardware communication independent from native .data import and export.
"""
from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot, QRectF
from PySide6.QtGui import QImage, QPixmap, QPainter, QColor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout, QFrame, QStyle
)

from material_icons import material_icon
from ui_dialogs import dialog_warning
from .protocol import RevASession, LANDSCAPE, PORTRAIT


THEME_PREVIEW_STYLE = """
QDialog#ThemePreviewDialog {
    background: #121621; color: #eef0fb; font-family: "Segoe UI"; font-size: 12px;
}
QDialog#ThemePreviewDialog QLabel { color: #e8ebf8; background: transparent; }
QFrame#PreviewHeader {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
      stop:0 #513269,stop:1 #2a263f);
    border: 1px solid #635079; border-radius: 10px;
}
QDialog#ThemePreviewDialog QLabel#PreviewTitle { color: #fff6ff; font-weight: 700; font-size: 15px; }
QDialog#ThemePreviewDialog QLabel#PreviewDimensions { color: #d3bce9; font-size: 11px; }
QDialog#ThemePreviewDialog QLabel#PreviewImage {
    background: #0e1524; border: 1px solid #435069;
    border-radius: 9px; color: #a4b4cd; padding: 8px;
}
QDialog#ThemePreviewDialog QComboBox {
    color: #f3f5ff; background: #252b3e;
    border: 1px solid #66637e; border-radius: 7px;
    min-height: 28px; padding: 4px 9px;
    selection-background-color: #70478b; selection-color: #ffffff;
}
QDialog#ThemePreviewDialog QComboBox:hover { border-color: #a58ac9; }
QDialog#ThemePreviewDialog QComboBox:focus { border-color: #21cbc5; }
QDialog#ThemePreviewDialog QComboBox:disabled {
    color: #b7c1d5; background: #222632; border-color: #41475a;
}
QDialog#ThemePreviewDialog QComboBox::drop-down { border: none; width: 23px; }
QDialog#ThemePreviewDialog QComboBox QAbstractItemView {
    background: #262b40; color: #f6f5ff;
    border: 1px solid #846d9d;
    outline: none; selection-background-color: #67487e;
    selection-color: #ffffff;
}
QDialog#ThemePreviewDialog QPushButton {
    color: #f1f3ff; background: #2b3347;
    border: 1px solid #5b627c; border-radius: 7px;
    min-height: 30px; padding: 5px 13px; font-weight: 600;
}
QDialog#ThemePreviewDialog QPushButton:hover {
    background: #35445e; border-color: #3bcfc9;
}
QDialog#ThemePreviewDialog QPushButton:pressed { background: #2c5565; }
QDialog#ThemePreviewDialog QPushButton:disabled {
    color: #8790a6; background: #202431; border-color: #384153;
}
QDialog#ThemePreviewDialog QPushButton#PreviewSendButton {
    background: #176f56; color: #f0fff8;
    border-color: #38c594; font-weight: 700;
}
QDialog#ThemePreviewDialog QPushButton#PreviewSendButton:hover { background: #21876b; }
QDialog#ThemePreviewDialog QLabel#PreviewStatus {
    color: #d2dcee; background: #22293b;
    border: 1px solid #39465f; border-radius: 7px;
    padding: 9px 11px;
}
QDialog#ThemePreviewDialog QSlider { background: transparent; border: none; }
QDialog#ThemePreviewDialog QSlider::groove:horizontal {
    height: 6px; background: transparent; border: none;
}
QDialog#ThemePreviewDialog QSlider::add-page:horizontal { background: transparent; }
QDialog#ThemePreviewDialog QSlider::sub-page:horizontal {
    background: #18cbc3; border-radius: 3px;
}
QDialog#ThemePreviewDialog QSlider::handle:horizontal {
    background: #fb83ad; width: 14px; margin: -5px 0; border-radius: 7px;
}
QDialog#ThemePreviewDialog QSlider:disabled::handle:horizontal { background: #798299; }
QDialog#ThemePreviewDialog QToolTip {
    color: #f4edff; background: #302c44; border: 1px solid #8362a0;
}
"""


class ClearBrightnessSlider(QSlider):
    """Draw only a track and handle, never the platform's grey slider plate.

    Mouse, keyboard and wheel events are still handled by QSlider, so existing
    signals and the application's synchronized brightness state are unchanged.
    """

    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.setMinimumHeight(26)
        self.setAutoFillBackground(False)
        self.setStyleSheet('background: transparent; border: none;')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        left = 9.0
        right = max(left + 1.0, float(self.width()) - 9.0)
        center_y = self.height() / 2.0
        progress = ((self.value() - self.minimum()) /
                    max(1, self.maximum() - self.minimum()))
        filled = (right - left) * progress
        # Match the Application Settings slider palette exactly. A disconnected
        # preview disables interaction, not the colors of the visible control.
        painter.setBrush(QColor('#3b4256'))
        painter.drawRoundedRect(QRectF(left, center_y - 3.0, right - left, 6.0), 3.0, 3.0)
        if filled > 0.0:
            painter.setBrush(QColor('#16c6c1'))
            painter.drawRoundedRect(QRectF(left, center_y - 3.0, filled, 6.0), 3.0, 3.0)
        handle_x = left + filled
        painter.setBrush(QColor('#ff7da2'))
        painter.drawEllipse(QRectF(handle_x - 7.0, center_y - 7.0, 14.0, 14.0))
        painter.end()


class _Worker(QObject):
    connected = Signal(str)
    result = Signal(object)
    disconnected = Signal()
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.session = None

    @Slot(str)
    def connect_port(self, port: str):
        try:
            if self.session is not None:
                raise RuntimeError('Already connected')
            self.session = RevASession.open_port(port)
            self.connected.emit(port)
        except Exception as exc:
            self.failed.emit(str(exc))

    @Slot(object, int)
    def send_image(self, frame, rotation):
        try:
            if self.session is None:
                raise RuntimeError('Connect to the display first')
            self.result.emit(self.session.send_image(frame, rotation=rotation))
        except Exception as exc:
            self.failed.emit(str(exc))

    @Slot(int)
    def brightness(self, percent):
        try:
            if self.session is None:
                raise RuntimeError('Not connected')
            self.session.set_brightness(percent)
            self.result.emit('Brightness updated')
        except Exception as exc:
            self.failed.emit(str(exc))

    @Slot()
    def disconnect(self):
        try:
            if self.session:
                self.session.close()
                self.session = None
            self.disconnected.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class DevicePreviewDialog(QDialog):
    connect_requested = Signal(str)
    send_requested = Signal(object, int)
    brightness_requested = Signal(int)
    disconnect_requested = Signal()
    brightness_changed = Signal(int)

    def __init__(self, parent=None, editor_frame_provider=None, brightness_value=100):
        super().__init__(parent)
        self.editor_frame_provider = editor_frame_provider
        self.setObjectName('ThemePreviewDialog')
        self.setWindowTitle('Theme Preview')
        self.setMinimumSize(525, 515)
        self.resize(655, 660)
        self.setStyleSheet(THEME_PREVIEW_STYLE)
        self.image = None
        self.busy = False
        self.connected = False
        self._closing = False
        self._disconnecting = False
        self._pending_brightness = None

        def button_icon(key, color, standard):
            icon = material_icon(key, color)
            return icon if icon is not None and not icon.isNull() else self.style().standardIcon(standard)

        header = QFrame()
        header.setObjectName('PreviewHeader')
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(15, 8, 15, 8)
        self.heading = QLabel('Theme Preview')
        self.heading.setObjectName('PreviewTitle')
        self.dimensions_label = QLabel('')
        self.dimensions_label.setObjectName('PreviewDimensions')
        header_row.addWidget(self.heading)
        header_row.addStretch(1)
        header_row.addWidget(self.dimensions_label)

        self.preview = QLabel('Canvas Preview')
        self.preview.setObjectName('PreviewImage')
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(285)

        self.ports = QComboBox()
        self.ports.setMinimumWidth(285)
        self.ports.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ports.setMinimumContentsLength(27)
        self.rotation = QComboBox()
        self.rotation.addItem('0°', 0)
        self.rotation.addItem('180°', 180)
        self.rotation.setCurrentIndex(1)
        self.rotation.setToolTip('Screen output rotation (does not change theme files)')

        self.refresh = QPushButton('Refresh COM Ports')
        self.refresh.setIcon(button_icon('preview_refresh_ports', '#e0edff', QStyle.StandardPixmap.SP_BrowserReload))
        self.connect_button = QPushButton('Connect')
        self.connect_button.setIcon(button_icon('preview_connect', '#b9fff0', QStyle.StandardPixmap.SP_DialogApplyButton))
        self.disconnect_button = QPushButton('Disconnect')
        self.disconnect_button.setIcon(button_icon('preview_disconnect', '#ffb9c9', QStyle.StandardPixmap.SP_DialogCancelButton))
        self.send_button = QPushButton('Send Preview')
        self.send_button.setObjectName('PreviewSendButton')
        self.send_button.setIcon(button_icon('preview_send', '#e6fff6', QStyle.StandardPixmap.SP_ArrowRight))
        for control in (self.refresh, self.connect_button, self.disconnect_button, self.send_button):
            control.setIconSize(QPixmap(18, 18).size())

        self.slider = ClearBrightnessSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(max(0, min(100, int(brightness_value))))
        self.slider.setToolTip('Preview brightness — synchronized with Application Settings')
        self.status = QLabel('Not connected')
        self.status.setObjectName('PreviewStatus')
        self.status.setWordWrap(True)
        self.send_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.slider.setEnabled(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 14, 15, 14)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addWidget(self.preview, 1)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        form.addRow('COM Port', self.ports)
        form.addRow('Screen Rotation', self.rotation)
        layout.addLayout(form)
        connection_row = QHBoxLayout()
        connection_row.setSpacing(9)
        for control in (self.refresh, self.connect_button, self.disconnect_button):
            connection_row.addWidget(control, 1)
        layout.addLayout(connection_row)
        layout.addWidget(self.send_button)
        light_row = QHBoxLayout()
        light_row.setSpacing(10)
        light_row.addWidget(QLabel('Brightness'))
        light_row.addWidget(self.slider, 1)
        layout.addLayout(light_row)
        layout.addWidget(self.status)

        # Throttle slider changes so the serial device is not flooded with
        # commands while the user is dragging or scrolling.
        self._brightness_timer = QTimer(self)
        self._brightness_timer.setSingleShot(True)
        self._brightness_timer.setInterval(130)
        self._brightness_timer.timeout.connect(self._flush_brightness)
        self.slider.valueChanged.connect(self._queue_brightness)
        self.slider.valueChanged.connect(self.brightness_changed.emit)

        self.thread = QThread(self)
        self.worker = _Worker()
        self.worker.moveToThread(self.thread)
        self.connect_requested.connect(self.worker.connect_port)
        self.send_requested.connect(self.worker.send_image)
        self.brightness_requested.connect(self.worker.brightness)
        self.disconnect_requested.connect(self.worker.disconnect)
        self.worker.connected.connect(self._on_connected)
        self.worker.result.connect(self._on_result)
        self.worker.failed.connect(self._on_failed)
        self.worker.disconnected.connect(self._on_disconnected)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.start()
        self.refresh.clicked.connect(self._refresh_ports)
        self.connect_button.clicked.connect(self._connect)
        self.send_button.clicked.connect(self._send)
        self.disconnect_button.clicked.connect(self._disconnect)
        self._refresh_ports()
        self._buttons()

    def set_image(self, image: Image.Image):
        if image.size not in (PORTRAIT, LANDSCAPE):
            raise ValueError(f'Expected exact 480x320 or 320x480, got {image.size}')
        self.image = image.copy().convert('RGB')
        rgb = self.image.tobytes()
        width, height = self.image.size
        qimg = QImage(rgb, width, height, width * 3, QImage.Format_RGB888).copy()
        self._preview_qimage = qimg
        orientation = 'Landscape' if (width, height) == LANDSCAPE else 'Portrait'
        orientation_and_size = f'({orientation} {width} × {height})'
        self.dimensions_label.setText(orientation_and_size)
        self.setWindowTitle(f'Theme Preview {orientation_and_size}')
        self._repaint_preview_pixmap()
        self._buttons()

    def _repaint_preview_pixmap(self):
        if hasattr(self, '_preview_qimage') and not self._preview_qimage.isNull():
            self.preview.setPixmap(QPixmap.fromImage(self._preview_qimage).scaled(
                max(1, self.preview.width() - 20), max(1, self.preview.height() - 20),
                Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._repaint_preview_pixmap()

    def set_qimage(self, image: QImage):
        q = image.convertToFormat(QImage.Format_RGB888)
        pil = Image.frombytes('RGB', (q.width(), q.height()),
                              bytes(q.bits()), 'raw', 'RGB', q.bytesPerLine(), 1)
        self.set_image(pil)

    def _refresh_ports(self):
        selected = self.ports.currentData()
        self.ports.clear()
        try:
            from serial.tools import list_ports
            devices = list(list_ports.comports())
            for info in devices:
                device = str(info.device)
                description = str(info.description or 'Serial Port')
                if description.endswith(' (' + device + ')'):
                    description = description[:-(len(device) + 3)]
                vid, pid = getattr(info, 'vid', None), getattr(info, 'pid', None)
                is_turing = (vid, pid) == (0x1A86, 0x5722)
                if is_turing:
                    display = f'{device} — Turing 3.5″ USB Screen'
                else:
                    display = f'{device} — {description}'
                self.ports.addItem(display, device)
                index = self.ports.count() - 1
                details = [display, description]
                if vid is not None and pid is not None:
                    details.append(f'USB VID:PID={vid:04X}:{pid:04X}')
                serial_number = getattr(info, 'serial_number', None)
                if serial_number:
                    details.append(f'Serial: {serial_number}')
                self.ports.setItemData(index, '\n'.join(details), Qt.ToolTipRole)
            if selected is not None and self.ports.findData(selected) >= 0:
                self.ports.setCurrentIndex(self.ports.findData(selected))
            else:
                for index, info in enumerate(devices):
                    if (getattr(info, 'vid', None), getattr(info, 'pid', None)) == (0x1A86, 0x5722):
                        self.ports.setCurrentIndex(index)
                        break
            if not devices:
                self.status.setText('No COM ports found')
        except ImportError:
            self.status.setText('COM support unavailable. Install pyserial.')
        self._buttons()

    def _buttons(self):
        self.connect_button.setEnabled(not self.busy and not self.connected and bool(self.ports.currentData()))
        self.send_button.setEnabled(not self.busy and self.connected and self.image is not None)
        self.disconnect_button.setEnabled(not self.busy and self.connected)
        self.refresh.setEnabled(not self.busy and not self.connected)
        self.ports.setEnabled(not self.busy and not self.connected)
        self.rotation.setEnabled(not self.busy)
        self.slider.setEnabled(self.connected and not self._closing)

    def _connect(self):
        port = self.ports.currentData()
        if not port:
            dialog_warning(self, 'COM Port', 'Select a COM port to connect.')
            return
        self.busy = True
        self._buttons()
        self.status.setText('Connecting…')
        self.connect_requested.emit(port)

    def _on_connected(self, port):
        self.connected = True
        self.busy = False
        self.status.setText(f'Connected to {port}')
        self._buttons()
        # Apply the current Application Settings brightness to hardware on connect.
        if not self._closing:
            self._pending_brightness = self.slider.value()
            self._brightness_timer.start(0)
        if self._closing:
            self._disconnect()

    def _send(self):
        if not self.connected or self.busy:
            return
        # The editor is still editable while this dialog is open; capture its
        # latest contents when Send Preview is pressed, without a refresh button.
        if self.editor_frame_provider is not None:
            try:
                self.set_qimage(self.editor_frame_provider())
            except Exception as exc:
                dialog_warning(self, 'Theme Preview', str(exc))
                return
        if self.image is None:
            return
        self.busy = True
        self._buttons()
        self.status.setText('Sending preview…')
        self.send_requested.emit(self.image.copy(), int(self.rotation.currentData()))

    def set_brightness(self, percent):
        """Use the editor's slider value without feedback loops."""
        percent = max(0, min(100, int(percent)))
        if self.slider.value() != percent:
            self.slider.setValue(percent)

    def _queue_brightness(self, percent):
        if not self.connected or self._closing:
            return
        self._pending_brightness = int(percent)
        self._brightness_timer.start()

    def _flush_brightness(self):
        if self._pending_brightness is None:
            return
        if not self.connected or self._closing:
            self._pending_brightness = None
            return
        if self.busy:
            return  # The completion callback sends the most recent value.
        value = self._pending_brightness
        self._pending_brightness = None
        self.busy = True
        self._buttons()
        self.brightness_requested.emit(value)

    def _on_result(self, result):
        self.busy = False
        if isinstance(result, str):
            if result != 'Brightness updated':
                self.status.setText(result)
        elif result.skipped:
            self.status.setText('Preview is already up to date')
        else:
            self.status.setText('Preview sent successfully')
        self._buttons()
        if self._closing:
            self._disconnect()
        elif self._pending_brightness is not None:
            self._brightness_timer.start(0)

    def _on_failed(self, error):
        disconnect_failed = self._disconnecting
        self._disconnecting = False
        self.busy = False
        self.status.setText(f'Connection error: {error}')
        self._buttons()
        dialog_warning(self, 'Theme Preview', str(error))
        if self._closing:
            if disconnect_failed:
                self.thread.finished.connect(self.close)
                self.thread.quit()
            else:
                self._disconnect()
        elif self._pending_brightness is not None:
            self._brightness_timer.start(0)

    def _disconnect(self):
        if self.busy or self._disconnecting:
            return
        self._pending_brightness = None
        self._brightness_timer.stop()
        self._disconnecting = True
        self.busy = True
        self._buttons()
        self.disconnect_requested.emit()

    def _on_disconnected(self):
        self.connected = False
        self.busy = False
        self._disconnecting = False
        self._pending_brightness = None
        self.status.setText('Disconnected')
        self._buttons()
        if self._closing:
            self.thread.finished.connect(self.close)
            self.thread.quit()

    def closeEvent(self, event):
        if self.busy:
            self._closing = True
            event.ignore()
            self.status.setText('Finishing current action…')
            return
        if self.thread.isRunning():
            event.ignore()
            self._closing = True
            self._disconnect()
        else:
            event.accept()
