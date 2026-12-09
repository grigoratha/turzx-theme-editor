"""Theme Studio's consistent, readable non-native Qt dialog chrome.

Only presentation is centralized here. Callers still own their decisions,
button meanings, filename filters, validation, and native theme operations.
No external resources, network, or native theme format changes are needed.
"""
from __future__ import annotations

import pathlib
import re
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QInputDialog, QMessageBox, QStyleFactory,
)


# Match the dark inspector card and legible input palette in Studio.
DIALOG_STYLE = """
QDialog, QMessageBox, QInputDialog, QFileDialog {
    background: #191c29;
    color: #eef0fb;
    font-family: "Segoe UI";
    font-size: 12px;
}
QLabel {
    background: transparent;
    color: #edf0f9;
    font-size: 12px;
    border: none;
}
QMessageBox QLabel { color: #f3f4fc; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #242a3b;
    color: #f5f4ff;
    border: 1px solid #62667e;
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 23px;
    selection-background-color: #675083;
    selection-color: #ffffff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #32cdc6;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background: #202431;
    color: #b6bed2;
    border-color: #41475a;
}
QComboBox::drop-down { border: none; width: 23px; }
QComboBox QAbstractItemView {
    background: #252a3b;
    color: #f6f5ff;
    border: 1px solid #806c9a;
    outline: none;
    selection-background-color: #62507e;
    selection-color: #ffffff;
}
QComboBox QAbstractItemView::item {
    color: #f6f5ff;
    min-height: 23px;
    padding: 4px 8px;
}
QComboBox QAbstractItemView::item:selected {
    background: #62507e;
    color: #ffffff;
}
QPushButton, QDialogButtonBox QPushButton {
    background: #303748;
    color: #f0f3ff;
    border: 1px solid #62687e;
    border-radius: 7px;
    padding: 6px 13px;
    min-height: 24px;
    font-weight: 600;
}
QPushButton:hover { background: #414961; border-color: #38d0ca; }
QPushButton:pressed { background: #28525e; }
QPushButton:default {
    background: #354357;
    border-color: #2ec9bf;
    color: #ffffff;
}
QPushButton:disabled {
    background: #222632;
    color: #adb4c6;
    border-color: #414657;
}
QCheckBox { color: #e6eaf7; spacing: 8px; }
QCheckBox::indicator {
    width: 15px;
    height: 15px;
}
QTreeView, QListView, QTableView {
    background: #1f2535;
    alternate-background-color: #252c40;
    color: #eaf0fd;
    border: 1px solid #46526b;
    border-radius: 6px;
    outline: none;
    selection-background-color: #594b79;
    selection-color: #ffffff;
}
QTreeView::item, QListView::item {
    color: #eaf0fd;
    min-height: 23px;
}
QTreeView::item:selected, QListView::item:selected {
    background: #594b79;
    color: #ffffff;
}
QTreeView::item:hover, QListView::item:hover {
    background: #35405a;
    color: #ffffff;
}
QHeaderView::section {
    background: #2b3146;
    color: #ecf0fa;
    border: none;
    border-bottom: 1px solid #505d78;
    padding: 5px 8px;
}
QToolButton {
    background: #293347;
    color: #ecf0fa;
    border: 1px solid #505e75;
    border-radius: 6px;
    padding: 4px;
}
QToolButton:hover { background: #37445d; border-color: #39d0c8; }
QSplitter::handle { background: #303749; }
QScrollBar:vertical { width: 10px; background: #1b2030; }
QScrollBar::handle:vertical {
    background: #625176;
    border-radius: 5px;
    min-height: 20px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { height: 10px; background: #1b2030; }
QScrollBar::handle:horizontal {
    background: #625176;
    border-radius: 5px;
    min-width: 20px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
QToolTip {
    background: #302c44;
    color: #f5f2ff;
    border: 1px solid #866e9d;
}
"""


def _dark_titlebar(window):
    """Best-effort native Windows dark caption, independent of OS version."""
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


def apply_dialog_theme(dialog):
    """Explicit palette plus local stylesheet prevents white-text/white-panel mixing."""
    fusion = QStyleFactory.create('Fusion')
    if fusion is not None:
        dialog.setStyle(fusion)
    palette = dialog.palette()
    for role, value in (
        (QPalette.ColorRole.Window, '#191c29'),
        (QPalette.ColorRole.WindowText, '#edf0f9'),
        (QPalette.ColorRole.Base, '#1f2535'),
        (QPalette.ColorRole.AlternateBase, '#252c40'),
        (QPalette.ColorRole.Text, '#f5f4ff'),
        (QPalette.ColorRole.Button, '#303748'),
        (QPalette.ColorRole.ButtonText, '#f0f3ff'),
        (QPalette.ColorRole.Highlight, '#594b79'),
        (QPalette.ColorRole.HighlightedText, '#ffffff'),
        (QPalette.ColorRole.ToolTipBase, '#302c44'),
        (QPalette.ColorRole.ToolTipText, '#f5f2ff'),
    ):
        palette.setColor(role, QColor(value))
    dialog.setPalette(palette)
    dialog.setStyleSheet(DIALOG_STYLE)
    # The HWND exists after the dialog is shown. Apply the caption then.
    QTimer.singleShot(0, lambda dlg=dialog: _dark_titlebar(dlg))
    return dialog


def _message(parent, icon, title, text, buttons, default_button=None):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(str(text))
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    box.setIcon(icon)
    box.setStandardButtons(buttons)
    if default_button is not None:
        box.setDefaultButton(default_button)
    box.setMinimumWidth(375)
    apply_dialog_theme(box)
    return box.exec()


def dialog_question(parent, title, text,
                    buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    default_button=None):
    return _message(parent, QMessageBox.Icon.Question, title, text, buttons, default_button)


def dialog_warning(parent, title, text):
    return _message(parent, QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok)


def dialog_error(parent, title, text):
    return _message(parent, QMessageBox.Icon.Critical, title, text, QMessageBox.StandardButton.Ok)


def dialog_information(parent, title, text):
    return _message(parent, QMessageBox.Icon.Information, title, text, QMessageBox.StandardButton.Ok)


def dialog_select_item(parent, title, label, options, selected=0):
    """Themed equivalent of QInputDialog.getItem with noneditable choices."""
    choices = list(options)
    dlg = QInputDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setLabelText(label)
    dlg.setComboBoxItems(choices)
    dlg.setComboBoxEditable(False)
    if choices:
        dlg.setTextValue(choices[max(0, min(int(selected), len(choices) - 1))])
    dlg.setMinimumWidth(360)
    apply_dialog_theme(dlg)
    accepted = dlg.exec() == QDialog.DialogCode.Accepted
    return (dlg.textValue() if accepted else '', accepted)


def _file_dialog(parent, title, path, name_filter=None, mode='open'):
    """Create a styled Qt file chooser rather than an unthemed Windows dialog."""
    dlg = QFileDialog(parent)
    # Qt requires this option before configuring other file dialog properties.
    dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dlg.setWindowTitle(title)
    if mode == 'directory':
        dlg.setFileMode(QFileDialog.FileMode.Directory)
        dlg.setOption(QFileDialog.Option.ShowDirsOnly, True)
        if path:
            dlg.setDirectory(str(path))
    else:
        dlg.setFileMode(QFileDialog.FileMode.ExistingFile if mode == 'open'
                        else QFileDialog.FileMode.AnyFile)
        dlg.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen if mode == 'open'
                          else QFileDialog.AcceptMode.AcceptSave)
        if mode == 'save':
            # Avoid Qt's automatic overwrite prompt, which otherwise appears
            # before Studio's own themed Replace Theme confirmation. JSON
            # overwrites are explicitly confirmed by dialog_save_file instead.
            dlg.setOption(QFileDialog.Option.DontConfirmOverwrite, True)
        if name_filter:
            dlg.setNameFilter(name_filter)
        if path:
            initial = pathlib.Path(path)
            if initial.suffix:
                if initial.parent != pathlib.Path('.'):
                    dlg.setDirectory(str(initial.parent))
                dlg.selectFile(initial.name)
            else:
                dlg.setDirectory(str(initial))
        if mode == 'save' and name_filter:
            match = re.search(r'\*\.([a-zA-Z0-9]+)', name_filter)
            if match:
                dlg.setDefaultSuffix(match.group(1))
    dlg.resize(780, 520)
    apply_dialog_theme(dlg)
    return dlg


def dialog_open_file(parent, title, directory='', name_filter=''):
    dlg = _file_dialog(parent, title, directory, name_filter, 'open')
    if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selectedFiles():
        return dlg.selectedFiles()[0], dlg.selectedNameFilter()
    return '', ''


def dialog_save_file(parent, title, directory='', name_filter='', confirm_replace=True):
    """Use a themed confirmation when a selected existing project is replaced.

    Callers that already prompt explicitly (native .data export) pass False.
    """
    dlg = _file_dialog(parent, title, directory, name_filter, 'save')
    if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selectedFiles():
        selected = dlg.selectedFiles()[0]
        if confirm_replace and pathlib.Path(selected).is_file():
            answer = dialog_question(
                parent, 'Replace file?',
                f'This file already exists. Replace it?\n\n{selected}',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return '', ''
        return selected, dlg.selectedNameFilter()
    return '', ''


def dialog_select_directory(parent, title, directory=''):
    dlg = _file_dialog(parent, title, directory, mode='directory')
    if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selectedFiles():
        return dlg.selectedFiles()[0]
    return ''
