"""Searchable offline icon picker for Turing Theme Studio Common -> Icon."""
from __future__ import annotations

import base64
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QVBoxLayout, QAbstractItemView,
)
from native_icon_pack import icon_catalog, icon_png_base64


class IconBrowserDialog(QDialog):
    """One standard selection dialog; never writes to the project until OK."""

    def __init__(self, color: str = '#A5DD6E', current: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Choose Icon — Offline Library')
        self.resize(690, 540)
        self.setMinimumSize(450, 340)
        self.setStyleSheet('''
            QDialog { background: #172030; color: #e6ecf5; }
            QLabel { color: #d7e5ed; }
            QLineEdit, QComboBox { background: #233047; color: #f2f7ff;
                border: 1px solid #53667c; border-radius: 6px; padding: 7px; }
            QListWidget { background: #141c2b; color: #e6ecf5;
                border: 1px solid #42536a; border-radius: 7px; }
            QListWidget::item { border-radius: 5px; }
            QListWidget::item:selected { background: #374e6b; color: white; }
            QPushButton { background: #28415a; color: #f3f8ff;
                border: 1px solid #56697c; border-radius: 6px; padding: 7px 12px; }
            QPushButton:disabled { color: #8695a3; }
        ''')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 13, 15, 13)
        layout.setSpacing(9)
        title = QLabel('Pick an icon · bundled SVGs · editable color and size')
        layout.addWidget(title)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search e.g. arrow, wifi, cpu, clock…')
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItem('All categories')
        for category in icon_catalog():
            self.category.addItem(category)
        filters.addWidget(self.category)
        layout.addLayout(filters)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setFlow(QListWidget.LeftToRight)
        self.grid.setWrapping(True)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(QSize(39, 39))
        self.grid.setGridSize(QSize(98, 79))
        self.grid.setSpacing(3)
        layout.addWidget(self.grid, 1)
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.confirm = actions.button(QDialogButtonBox.Ok)
        self.confirm.setText('Use Icon')
        self.confirm.setEnabled(False)
        actions.accepted.connect(self._confirm_selection)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self.grid.itemDoubleClicked.connect(lambda _item: self._confirm_selection())
        self.grid.itemSelectionChanged.connect(self._selection_changed)
        self.search.textChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.choice = None
        self._catalog = icon_catalog()
        self._rows = []
        for category, names in self._catalog.items():
            for name in names:
                pixmap = QPixmap()
                pixmap.loadFromData(base64.b64decode(icon_png_base64(name, color, 48, 48)))
                item = QListWidgetItem(QIcon(pixmap), name.replace('-', ' '))
                item.setData(Qt.UserRole, name)
                item.setData(Qt.UserRole+1, category)
                item.setToolTip(f'{name} · {category}')
                self.grid.addItem(item)
                self._rows.append(item)
                if current == name:
                    self.grid.setCurrentItem(item)
        if not current:
            self.grid.clearSelection()
        self._filter()
        self.search.setFocus()

    def _selection_changed(self):
        item = self.grid.currentItem()
        self.confirm.setEnabled(bool(item and not item.isHidden() and item.isSelected()))

    def _filter(self, *_):
        query = self.search.text().strip().casefold()
        category = self.category.currentText()
        for item in self._rows:
            matches = (category == 'All categories' or category == item.data(Qt.UserRole+1))
            matches = matches and (not query or query in item.data(Qt.UserRole).replace('-', ' '))
            item.setHidden(not matches)
        self._selection_changed()

    def _confirm_selection(self):
        current = self.grid.currentItem()
        if current is None or current.isHidden() or not current.isSelected():
            return
        self.choice = current.data(Qt.UserRole)
        self.accept()
