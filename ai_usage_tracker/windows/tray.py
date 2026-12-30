"""Qt's Windows platform plugin owns Shell_NotifyIcon, HICONs and TaskbarCreated recovery."""
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from ..config import valid_icon_path
from ..notifications import Alert
from ..paths import config_dir
from ..portable import ServiceUnavailable
from . import Badge, Group

ASSETS: Final = Path(__file__).resolve().parents[2] / 'assets' / 'providers'
FILES: Final = {'openrouter': 'balance.png', 'codex': 'quota.png', 'claude': 'claude.png'}
LIMIT: Final = 1024 * 1024


def artwork(group: Group) -> QImage:
    if not group.show_icons:
        return QImage()
    paths = [config_dir() / 'icons' / f'{group.key}.png', ASSETS / FILES[group.key]]
    if group.path:
        paths.insert(0, Path(group.path))
    for path in paths:
        if not valid_icon_path(str(path)):
            continue
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
                continue
            with path.open('rb') as stream:
                data = stream.read(LIMIT + 1)
        except OSError:
            continue
        if len(data) > LIMIT or b'acTL' in data or not data.startswith(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR'):
            continue
        if all(0 < int.from_bytes(data[i:i+4], 'big') <= 1024 for i in (16, 20)):
            image = QImage.fromData(data)
            if not image.isNull():
                return image
    return QImage()


def draw(group: Group | None, dark: bool) -> QIcon:
    mark = artwork(group) if group else QImage()
    level = group.level if group else 0
    background = ('#f8fafc' if dark else '#171c25', '#f6d32d', '#b42330')[level]
    foreground = '#171c25' if QColor(background).lightness() > 150 else '#ffffff'
    label = group.label if group else '≡'
    result = QIcon()
    for size in (16, 20, 24, 28, 32, 40, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(QColor(background))
        painter = QPainter(pixmap)
        try:
            top = 0
            if not mark.isNull():
                top = round(size * .38)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                scaled = mark.scaled(top, top, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                painter.drawImage((size - scaled.width()) // 2, 0, scaled)
            font = QFont('Segoe UI')
            font.setBold(True)
            for pixels in range(size - top, 3, -1):
                font.setPixelSize(pixels)
                metrics = QFontMetrics(font)
                if metrics.horizontalAdvance(label) <= size and metrics.tightBoundingRect(label).height() <= size-top:
                    break
            painter.setFont(font)
            painter.setPen(QColor(foreground))
            painter.drawText(QRect(0, top, size, size-top), Qt.AlignmentFlag.AlignCenter, label)
        finally:
            painter.end()
        result.addPixmap(pixmap)
    return result


class TrayIcon:
    def __init__(self, menu: QMenu) -> None:
        self.tray = QSystemTrayIcon(menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.activate)
        self.last = None

    def activate(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger and self.tray.isVisible():
            self.tray.contextMenu().popup(QCursor.pos())

    def update(self, badge: Badge) -> None:
        dark = QApplication.palette().window().color().lightness() < 128
        state = (badge, dark, QApplication.primaryScreen().devicePixelRatio())
        if self.last != state:
            image = draw(badge.primary, dark)
            self.last = None
            self.tray.setIcon(image)
            self.tray.setToolTip(badge.tip.encode('utf-16-le')[:254].decode('utf-16-le', 'ignore'))
            self.tray.show()
            self.last = state

    def notify(self, alert: Alert) -> None:
        if not self.tray.supportsMessages():
            raise ServiceUnavailable('Tray notifications unavailable')
        kinds = QSystemTrayIcon.MessageIcon
        self.tray.showMessage(alert.title, alert.body, kinds.Critical if alert.critical else kinds.Information)

    def close(self) -> None:
        self.tray.hide()
        self.tray.setContextMenu(None)
        self.tray.deleteLater()


class Tray:
    def __init__(self, actions: tuple[tuple[str, Callable[[], None]], ...],
                 open_url: Callable[[str], None]) -> None:
        self.popup = QMenu()
        self.actions = actions
        self.open_url = open_url
        self.groups: tuple[Group, ...] | None = None

    def create(self) -> TrayIcon:
        return TrayIcon(self.popup)

    def menu(self, groups: tuple[Group, ...]) -> None:
        if self.groups == groups:
            return
        # Decode every image before touching the shared live menu or its cache.
        titles = [(group, QIcon(QPixmap.fromImage(artwork(group)))) for group in groups]
        self.groups = None
        self.popup.clear()
        for group, icon in titles:
            title = self.popup.addAction(group.title.replace('&', '&&'))
            title.setEnabled(False)
            title.setIcon(icon)
            for line in group.lines:
                self.popup.addAction(line.replace('&', '&&')).setEnabled(False)
            for link in group.links:
                self.popup.addAction(link.label).triggered.connect(
                    lambda checked=False, url=link.url: self.open_url(url))
            self.popup.addSeparator()
        for label, callback in self.actions:
            self.popup.addAction(label).triggered.connect(callback)
        self.groups = groups

    def close(self) -> None:
        self.popup.hide()
        self.popup.clear()
        self.popup.deleteLater()
