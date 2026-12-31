import sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path, PureWindowsPath

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

sys.path.insert(0, str(Path(SPECPATH).parents[1]))
from tools.packaging import notices
from tools.packaging.freeze import DATA, IDENTIFIER, NAME, ROOT, checked_target, PreflightError

target, tag, *options = sys.argv[1:]
qt_inputs = options[-1:] == ['--macos-qt-inputs']
if qt_inputs:
    options.pop()
    if target not in ('macos-arm64', 'macos-x64') or '--smoke' in options:
        raise PreflightError('Expected normal macOS build')
if options not in ([], ['--smoke'], ['--freezer-inputs']):
    raise PreflightError('Unexpected spec arguments')
checked_target(target, tag)
mac = target.startswith('macos-')
arch = {'macos-arm64': 'arm64', 'macos-x64': 'x86_64', 'windows-x64': None}[target]
native = ['objc', 'Foundation', 'AppKit', 'Security', 'UserNotifications'] if mac else ['win32cred']
excluded = ['win32cred', 'ai_usage_tracker.windows'] if mac else [
    'ai_usage_tracker.macos', 'objc', 'Foundation', 'AppKit', 'Security', 'UserNotifications']
data = [(str(ROOT / name), str(Path(name).parent)) for name in (*DATA, *notices.files(mac))]
# PyInstaller's PySide6 hooks select plugins for the imported Qt modules.
scripts = [str(ROOT / 'tools/packaging/launcher.py')]
if options == ['--smoke']:
    scripts.insert(0, str(ROOT / 'tools/packaging/frozen_probe.py'))
a = Analysis(scripts, pathex=[str(ROOT)],
             datas=data + collect_data_files('tzdata'),
             hiddenimports=native + collect_submodules('tzdata') + [
                 'ai_usage_tracker.' + target.partition('-')[0],
                 'PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets'],
             excludes=excluded + ['gi', 'ai_usage_tracker.desktop', 'ai_usage_tracker.ui',
                                   'PyQt5', 'PyQt6', 'PySide2', 'tkinter'])
if options == ['--freezer-inputs']:
    from tools.packaging import freezer_inputs
    report = freezer_inputs.Build(target, tag).encode(a.pure, a.scripts)
shell = ('macos', 'macos.services', 'macos.login', 'macos.appkit', 'macos.icons') if mac else (
    'windows', 'windows.services', 'windows.tray')
required = {'ai_usage_tracker.' + name for name in (
    'qtapp', 'qtapp.__main__', 'qtapp.host', 'qtapp.dialog', 'qtapp.forms', 'qtapp.preferences',
    'qtapp.preview', 'portable', 'config', 'scheduler', *shell)}
required.update(['PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets', 'tzdata', *native])
collected = {name for name, _, kind in a.pure if kind.startswith('PYMODULE')}
for dest, _, kind in a.binaries:
    if kind == 'EXTENSION':
        path = Path(dest) if mac else PureWindowsPath(dest)
        stem, dot, suffix = path.name.partition('.')
        if dot + suffix not in EXTENSION_SUFFIXES:
            continue
        # PyInstaller's pyimod04_pywin32 adds the relocated win32 directory to sys.path.
        if not mac and path.parent == PureWindowsPath('win32') and stem == 'win32cred':
            collected.add('win32cred')
            continue
        collected.add('.'.join((*path.parts[:-1], stem)))
if required - collected:
    raise PreflightError(f'Missing frozen modules: {sorted(required - collected)}')
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, console=False,
          upx=False, target_arch=arch)
if qt_inputs:
    from tools.packaging import macos_qt_inputs
    qt_report = macos_qt_inputs.capture(target, tag, a.binaries)
folder = COLLECT(exe, a.binaries, a.datas, upx=False, name=NAME)
if mac:
    from contextlib import nullcontext
    if qt_inputs:
        from PyInstaller.building import osx
        from tools.packaging import macos_qt_bundle
        trace = macos_qt_bundle.Trace(qt_report, Path(DISTPATH) / (NAME + '.app'))
    with trace.observe(osx) if qt_inputs else nullcontext():
        app = BUNDLE(folder, name=NAME + '.app', bundle_identifier=IDENTIFIER,
                     version=tag[1:].partition('-')[0], info_plist={'LSUIElement': True})
if options == ['--freezer-inputs']:
    freezer_inputs.publish(Path(workpath), Path(DISTPATH), report)
if qt_inputs:
    qt_report.publish(Path(DISTPATH))
    trace.publish()
