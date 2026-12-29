from concurrent.futures import Future
from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLineEdit, QListWidget, QPushButton, QStackedWidget,
                               QTabWidget, QVBoxLayout)

from .. import config, credentials
from ..version import VERSION
from . import preferences
from .forms import Field, Page, choice, label
from .preview import Strip

if TYPE_CHECKING:
    from .host import Host


class Dialog(QDialog):
    def __init__(self, host: 'Host', welcome: bool):
        super().__init__()
        self.host = host
        self.current = host.runtime.current
        self.fields: dict[str, Field] = {}
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName('New OpenRouter key for keyring')
        self.key.setPlaceholderText('Leave blank to keep existing key')
        self.finished.connect(self.key.clear)
        self.error = label('')
        self.error.setAccessibleName('Settings status')
        self.mode = choice(preferences.MODES[host.platform], host.mode)
        self.mode.setAccessibleName('Display mode')
        self.setWindowTitle('Welcome to AI Usage Tracker' if welcome else 'AI Usage Tracker Settings')
        self.resize(520 if welcome else 840, 620)
        self.setStyleSheet('''
            QListWidget::item { padding: 9px; }
            QGroupBox { font-weight: bold; margin-top: 12px; padding: 14px 8px 8px;
                        border: 1px solid palette(mid); border-radius: 8px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
            QLineEdit, QComboBox, QPushButton { min-height: 26px; }
            QTabBar::tab { padding: 9px 14px; }
            QTabBar::tab:selected { border-bottom: 3px solid palette(highlight); }
            QLabel#heading { font-size: 16px; font-weight: bold; padding: 6px; }
        ''')
        root = QHBoxLayout(self)
        column = QVBoxLayout()
        heading = label('Choose what to monitor')
        heading.setObjectName('heading')
        column.addWidget(heading)
        if welcome:
            column.addWidget(label('Test once or save to start regular checks. Leave all off to set up later.'))
            page = Page(self.current, self.fields)
            for provider in preferences.NAMES:
                self.provider(page, provider, True)
            column.addWidget(page, 1)
        else:
            self.nav = QListWidget()
            self.nav.setAccessibleName('Settings sections')
            self.nav.setFixedWidth(max(150, self.fontMetrics().horizontalAdvance('Notifications') + 40))
            root.addWidget(self.nav)
            stack = QStackedWidget()
            self.nav.currentRowChanged.connect(stack.setCurrentIndex)
            self.nav.currentTextChanged.connect(heading.setText)
            self.pages(stack)
            self.nav.setCurrentRow(0)
            column.addWidget(stack, 1)
        root.addLayout(column, 1)
        self.sample = Strip()
        column.addWidget(self.sample)
        column.addWidget(self.error)
        buttons = QDialogButtonBox.StandardButton
        self.buttons = QDialogButtonBox(buttons.Save | buttons.Cancel)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        column.addWidget(self.buttons)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        for widget in self.fields.values():
            match widget:
                case QCheckBox():
                    widget.toggled.connect(self.preview)
                case QComboBox():
                    widget.currentIndexChanged.connect(self.preview)
                case QLineEdit():
                    widget.textChanged.connect(self.preview)
        self.preview()

    def pages(self, stack: QStackedWidget) -> None:
        def add(name: str) -> Page:
            page = Page(self.current, self.fields)
            self.nav.addItem(name)
            stack.addWidget(page)
            return page

        page = add('General')
        page.group('Startup', 'general')
        page.field('launch_on_login', 'Start at login')
        page.group('Display', 'general')
        page.form.addRow('Display mode', self.mode)
        page.form.addRow(label('Single combines providers. Providers gives each its own tray icon.'
                               if self.host.platform == 'win32' else 'Compact shortens the menu bar display.'))
        page.field('show_disconnected', 'Show disconnected providers')
        page.field('timezone', 'Time zone (system or IANA name)')
        page.field('time_format', 'Time format', ('system', '12h', '24h'))
        self.nav.addItem('Providers')
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        stack.addWidget(self.tabs)
        for provider, title in preferences.NAMES.items():
            page = Page(self.current, self.fields)
            self.tabs.addTab(page, title)
            self.provider(page, provider, False)
        add('Appearance').appearance()
        page = add('Notifications')
        page.group('Desktop notifications', 'notifications')
        page.field('enabled', 'Enable notifications')
        page.field('recovery', 'Notify when a provider recovers')
        page.form.addRow(label('Set individual alerts and thresholds under Providers.'))
        page = add('Advanced')
        page.group('Connection failures', 'advanced')
        page.field('stale_after_failures', 'Failures before marking data stale')
        page = add('About')
        page.group('AI Usage Tracker', 'general')
        page.form.addRow(label(f'Version {VERSION} · blackbxdev\nPolyForm Shield 1.0.0'))

    def provider(self, page: Page, name: str, welcome: bool) -> None:
        prefix = 'providers.' + name
        page.group(preferences.NAMES[name] if welcome else 'Monitoring', prefix)
        page.field('enabled', 'Enable monitoring')
        if not welcome:
            page.field('alerts_enabled', 'Provider alerts')
            page.field('refresh_seconds', 'Refresh interval (s)')
        if name == 'openrouter':
            source = page.field('credential_source', 'Key source', ('environment', 'keyring'))
            page.form.addRow('New key for keyring', self.key)
            page.form.addRow(label('Environment reads OPENROUTER_API_KEY. Save replaces a key only if entered.'))
            page.field('workspace_id', 'Workspace ID (optional)')

            def update_source() -> None:
                active = source.currentData() == 'keyring'
                if not active:
                    self.key.clear()
                form.setRowVisible(self.key, active)

            form = page.form
            source.currentIndexChanged.connect(update_source)
            update_source()
        else:
            page.form.addRow(label('Sign in separately with the Codex CLI.' if name == 'codex' else
                                   'Reads local Claude observations only. Status line setup is not available here.'))
            page.field('metric', 'Allowance remaining', ('weekly', 'session'))
        if name != 'claude':
            self.connection(page, name)
        if welcome:
            return
        page.group('Alert thresholds', prefix)
        if name == 'openrouter':
            page.field('burn_alert_per_minute', 'Spending ($/min)')
            page.field('rolling_window_seconds', 'Rolling window (s)')
            page.field('baseline_gap_seconds', 'Baseline gap (s)')
        else:
            page.field('warning_percent', 'Warning (%)')
            if name == 'codex':
                page.field('critical_percent', 'Critical (%)')
        if name != 'claude':
            page.field('cooldown_seconds', 'Alert cooldown (s)')
        page.group('Display', prefix)
        if name == 'codex':
            page.field('show_credits', 'Show credits')
            page.field('show_models', 'Show models')
        page.field('decimals', 'Decimal places (0–8)')

    def connection(self, page: Page, name: str) -> None:
        button = QPushButton('Test connection')
        button.setAccessibleName('Test ' + preferences.NAMES[name] + ' connection')
        status = label('Not tested')
        page.form.addRow(status, button)
        enabled = self.fields[page.prefix + 'enabled']
        button.setEnabled(enabled.isChecked())
        enabled.toggled.connect(button.setEnabled)

        revision = 0

        def invalidate() -> None:
            nonlocal revision
            revision += 1
            status.setText('Not tested')

        if name == 'openrouter':
            self.key.textChanged.connect(invalidate)
            self.fields[page.prefix + 'credential_source'].currentIndexChanged.connect(invalidate)

        def done(tested: int, job: Future[None]) -> None:
            if self.host.dialog is self:
                page.setEnabled(True)
                if tested == revision:
                    status.setText('Check sign-in and retry' if job.exception() else 'Connected')

        def test() -> None:
            draft = self.validate()
            if draft:
                pending = self.key.text() if name == 'openrouter' else ''
                work = partial(preferences.probe, self.host.runtime.services, draft, name, pending)
                page.setEnabled(False)
                status.setText('Testing…')
                self.host.submit(work, partial(done, revision))
        button.clicked.connect(test)

    def draft(self) -> config.Config:
        values = {}
        for path, widget in self.fields.items():
            match widget:
                case QCheckBox():
                    values[path] = widget.isChecked()
                case QComboBox():
                    values[path] = widget.currentData()
                case QLineEdit():
                    values[path] = widget.text()
        return preferences.edit(self.current, values)

    def preview(self) -> None:
        try:
            draft = self.draft()
        except config.ConfigError:
            self.sample.display(None)
            return
        self.sample.display(draft)

    def validate(self) -> config.Config | None:
        self.error.clear()
        try:
            return self.draft()
        except config.ConfigError as exc:
            self.error.setText(str(exc))
            return None

    def save(self) -> None:
        draft = self.validate()
        if not draft:
            return
        pending = self.key.text()
        if pending:
            try:
                self.host.runtime.save_key(pending)
            except credentials.CredentialError:
                self.error.setText('Enter a single key without spaces or line breaks.')
                return
            except (RuntimeError, OSError):
                self.error.setText('Cannot save the key. Check your keyring and retry.')
                return
            self.key.clear()
        try:
            saved = self.host.apply(draft, self.mode.currentData())
        except (OSError, RuntimeError, ValueError):
            self.error.setText(('Key saved. ' if pending else '') + 'Save incomplete. Check startup and storage access.')
            return
        if saved:
            self.accept()
        else:
            self.error.setText('Display mode not saved. Other settings saved. '
                               'Choose Save to retry the mode or Cancel to keep the previous mode.')
