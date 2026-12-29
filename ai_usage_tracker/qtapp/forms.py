from itertools import permutations
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import config
from .preferences import NAMES, section

type Field = QCheckBox | QComboBox | QLineEdit


def label(text: str) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


def choice(values: tuple[str, ...], current: str) -> QComboBox:
    box = QComboBox()
    for value in values:
        title = ' → '.join(NAMES[k] for k in value.split(',')) if ',' in value else value.capitalize()
        box.addItem(title, value)
    box.setCurrentIndex(box.findData(current))
    return box


class Page(QScrollArea):
    def __init__(self, current: config.Config, fields: dict[str, Field]):
        super().__init__()
        self.current = current
        self.fields = fields
        body = QWidget()
        self.column = QVBoxLayout(body)
        self.column.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.column.setSpacing(16)
        self.setWidget(body)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)

    def group(self, name: str, prefix: str) -> None:
        box = QGroupBox(name)
        self.column.addWidget(box)
        self.form = QFormLayout(box)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setVerticalSpacing(12)
        self.prefix = prefix + '.'

    def field(self, key: str, title: str, options: tuple[str, ...] = ()) -> Field:
        path = self.prefix + key
        group, name = section(self.current, path)
        value = group[name]
        if isinstance(value, bool):
            widget = QCheckBox(title)
            widget.setChecked(value)
            self.form.addRow(widget)
        else:
            text = ','.join(map(str, value)) if isinstance(value, list) else str(value if value is not None else '')
            widget = choice(options, text) if options else QLineEdit(text)
            self.form.addRow(title, widget)
        widget.setAccessibleName(title)
        widget.setObjectName(path)
        self.fields[path] = widget
        return widget

    def appearance(self) -> None:
        self.group('Sample strip and native display', 'appearance')
        self.field('order', 'Provider order', tuple(','.join(p) for p in permutations(NAMES)))
        self.field('show_icons', 'Show icons')
        self.field('highlight_burn', 'Highlight high spending')
        self.field('font_size', 'Font size')
        self.field('icon_size', 'Icon size')
        self.field('icon_gap', 'Icon gap')
        self.field('provider_gap', 'Provider gap')
        self.form.addRow(label('Native menus may limit sizing and spacing.'))
        self.group('Provider icons', 'appearance.icon_paths')
        self.form.addRow(label('Choose a still PNG up to 1 MiB and 1024 × 1024. Keep the file in place.'))
        for provider, title in NAMES.items():
            self.icon_row(provider, title)

    def icon_row(self, provider: str, title: str) -> None:
        path = QLineEdit(self.current['appearance']['icon_paths'][provider] or '')
        path.setPlaceholderText('Default')
        path.setReadOnly(True)
        path.setAccessibleName(title + ' icon')
        self.fields[self.prefix + provider] = path
        preview = QLabel()
        error = label('')
        error.hide()

        def select() -> None:
            filename, _ = QFileDialog.getOpenFileName(self, title, '', 'PNG (*.png)')
            if not filename:
                return
            image = read_icon(filename)
            if image.isNull():
                error.setText('Choose a smaller, valid still PNG.')
                error.show()
                return
            error.hide()
            preview.setPixmap(QPixmap.fromImage(image).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio))
            path.setText(filename)

        row = QHBoxLayout()
        row.addWidget(preview)
        row.addWidget(path, 1)
        choose = QPushButton('Choose PNG…')
        choose.setAccessibleName('Choose ' + title + ' PNG')
        choose.clicked.connect(select)
        reset = QPushButton('Reset')
        reset.setAccessibleName('Reset ' + title + ' icon')
        reset.clicked.connect(path.clear)
        reset.clicked.connect(preview.clear)
        reset.clicked.connect(error.hide)
        row.addWidget(choose)
        row.addWidget(reset)
        self.form.addRow(title, row)
        self.form.addRow(error)


def read_icon(filename: str) -> QImage:
    if not config.valid_icon_path(filename) or not Path(filename).is_file():
        return QImage()
    try:
        with Path(filename).open('rb') as stream:
            data = stream.read(1048577)
    except OSError:
        return QImage()
    if len(data) > 1048576 or not data.startswith(b'\x89PNG\r\n\x1a\n') or b'acTL' in data:
        return QImage()
    if max(int.from_bytes(data[i:i+4], 'big') for i in (16, 20)) > 1024:
        return QImage()
    return QImage.fromData(data, 'PNG')
