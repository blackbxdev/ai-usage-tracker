from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from typing import Protocol

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import config, portable
from ..contracts import Snapshot
from ..scheduler import Complete, Work
from . import preferences
from .dialog import Dialog


class Shell(Protocol):
    services: portable.Services

    def render(self, views: dict[str, Snapshot], settings: config.Config, mode: str) -> None: ...
    def close(self) -> None: ...


class Host(QObject):
    ready = Signal(object)

    def __init__(self, platform: str, factory: Callable[..., Shell], store: QSettings | None = None):
        super().__init__()
        self.platform = platform
        self.store = store or QSettings('blackbxdev', 'AI Usage Tracker')
        self.mode = preferences.mode(platform, self.store.value('displayMode'))
        self.closed = False
        self.dialog: Dialog | None = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.ready.connect(self.deliver, Qt.ConnectionType.QueuedConnection)
        self.shell = factory(refresh=self.refresh, settings=self.settings, quit=self.quit, open_url=self.open_url)
        self.pool = ThreadPoolExecutor(max_workers=4)
        try:
            self.runtime = portable.Runtime(self.dispatch, self.shell.services)
        except Exception:
            self.pool.shutdown(wait=False)
            self.shell.close()
            raise

    def start(self) -> None:
        self.tick()
        self.timer.start(1000)
        if self.runtime.first_launch:
            self.show_dialog(True)

    @Slot(object)
    def deliver(self, action: Callable[[], None]) -> None:
        if not self.closed:
            action()

    def submit[T](self, work: Callable[[], T], done: Callable[[Future[T]], None]) -> Future[T]:
        def post(future: Future[T]) -> None:
            if not self.closed:
                with suppress(RuntimeError):
                    self.ready.emit(lambda: done(future))

        job = self.pool.submit(work)
        job.add_done_callback(post)
        return job

    def dispatch(self, work: Work, complete: Complete) -> None:
        def done(job: Future[Snapshot | None]) -> None:
            if complete(job.result()):
                self.render()
        self.submit(work, done)

    def render(self) -> None:
        if not self.closed:
            self.shell.render(self.runtime.views(), self.runtime.current, self.mode)

    def tick(self, force: bool = False) -> None:
        if not self.closed:
            self.runtime.tick(force=force)
            self.render()

    def refresh(self) -> None:
        self.tick(True)

    def open_url(self, url: str) -> None:
        try:
            self.runtime.open_url(url)
        except (OSError, RuntimeError):
            QMessageBox.warning(self.dialog, 'AI Usage Tracker', 'Could not open the browser.')

    def settings(self) -> None:
        self.show_dialog(False)

    def show_dialog(self, welcome: bool) -> None:
        if self.closed:
            return
        if self.dialog is None:
            self.dialog = Dialog(self, welcome)
            self.dialog.finished.connect(self.dismiss)
        self.dialog.showNormal()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def dismiss(self) -> None:
        if self.dialog:
            self.dialog.deleteLater()
            self.dialog = None

    def apply(self, draft: config.Config, mode: str) -> bool:
        """Commit shared settings and return whether the display mode also saved."""
        if self.runtime.first_launch or draft != self.runtime.current:
            self.runtime.apply(draft)
        if mode != self.mode:
            # Reopen on retry: QSettings retains its first error even after recovery.
            store = self.store
            if store.status() != QSettings.Status.NoError:
                if store.organizationName():
                    self.store = QSettings(store.format(), store.scope(),
                                           store.organizationName(), store.applicationName())
                else:
                    self.store = QSettings(store.fileName(), store.format())
            self.store.setValue('displayMode', mode)
            self.store.sync()
            if self.store.status() != QSettings.Status.NoError:
                # Don't let a deferred sync publish the failed choice after Cancel.
                self.store.setValue('displayMode', self.mode)
                self.store.sync()
            else:
                self.mode = mode
        self.tick()
        return self.mode == mode

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        if self.dialog:
            self.dialog.reject()
        self.runtime.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.shell.close()

    def quit(self) -> None:
        self.close()
        QApplication.quit()
