from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QScrollArea, QWidget

from ..config import Config
from .forms import read_icon
from .preferences import NAMES

ICONS = Path(__file__).resolve().parents[2] / 'assets' / 'providers'
FILES = {'openrouter': 'balance.png', 'codex': 'quota.png', 'claude': 'claude.png'}


class Strip(QWidget):
    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.addWidget(QLabel('Sample strip'))
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFixedHeight(64)
        row.addWidget(self.area, 1)
        self.high = QCheckBox('Simulate high spend')
        self.high.toggled.connect(lambda: self.display(self.draft))
        row.addWidget(self.high)
        self.icons: dict[str, tuple[str, QPixmap]] = {}

    def display(self, draft: Config | None) -> None:
        self.draft = draft
        self.high.setEnabled(bool(draft and draft['providers']['openrouter']['enabled']))
        if not draft:
            self.area.setWidget(QLabel('Check settings to preview.'))
            return
        appearance = draft['appearance']
        strip = QWidget()
        row = QHBoxLayout(strip)
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.setSpacing(0)
        for name in appearance['order']:
            settings = draft['providers'][name]
            if not settings['enabled']:
                continue
            if row.count():
                row.addSpacing(appearance['provider_gap'])
            digits = settings['decimals']
            if name == 'openrouter':
                text = f'${42.75:.{digits}f}'
            else:
                amount = (74 if name == 'codex' else 61) if settings['metric'] == 'weekly' else 38
                text = f'{amount:.{digits}f}%'
                if settings.get('show_credits'):
                    text += ' · 13 cr'
            if appearance['show_icons']:
                path = appearance['icon_paths'][name] or str(ICONS / FILES[name])
                if name not in self.icons or self.icons[name][0] != path:
                    self.icons[name] = path, QPixmap.fromImage(read_icon(path))
                icon = QLabel(NAMES[name])
                image = self.icons[name][1]
                size = appearance['icon_size']
                if not image.isNull():
                    icon.setPixmap(image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
                row.addWidget(icon)
                row.addSpacing(appearance['icon_gap'])
            value = QLabel(text)
            value.setAccessibleName(NAMES[name] + ' ' + text)
            font = value.font()
            font.setPixelSize(appearance['font_size'])
            value.setFont(font)
            if name == 'openrouter' and appearance['highlight_burn'] and self.high.isChecked():
                value.setStyleSheet('background: #ffcd76; color: #241400; padding: 2px;')
            row.addWidget(value)
        if not row.count():
            row.addWidget(QLabel('No providers enabled'))
        self.area.setWidget(strip)
