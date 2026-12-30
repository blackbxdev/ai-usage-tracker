import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

sys.path.insert(0, str(Path(SPECPATH).parents[1]))
from tools.packaging.freeze import DATA, IDENTIFIER, NAME, ROOT, checked_target

target, tag = sys.argv[1:]
checked_target(target, tag)
mac = target.startswith('macos-')
arch = {'macos-arm64': 'arm64', 'macos-x64': 'x86_64', 'windows-x64': None}[target]
native = ['objc', 'Foundation', 'AppKit', 'Security', 'UserNotifications'] if mac else ['win32cred']
excluded = ['win32cred', 'ai_usage_tracker.windows'] if mac else [
    'ai_usage_tracker.macos', 'objc', 'Foundation', 'AppKit', 'Security', 'UserNotifications']
data = [(str(ROOT / name), str(Path(name).parent)) for name in DATA]
# PyInstaller's PySide6 hooks select plugins for the imported Qt modules.
a = Analysis([str(ROOT / 'tools/packaging/launcher.py')], pathex=[str(ROOT)],
             datas=data + collect_data_files('tzdata'),
             hiddenimports=native + collect_submodules('tzdata') + [
                 'ai_usage_tracker.' + target.partition('-')[0],
                 'PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets'],
             excludes=excluded + ['gi', 'ai_usage_tracker.desktop', 'ai_usage_tracker.ui',
                                   'PyQt5', 'PyQt6', 'PySide2', 'tkinter'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, console=False,
          upx=False, target_arch=arch)
folder = COLLECT(exe, a.binaries, a.datas, upx=False, name=NAME)
if mac:
    app = BUNDLE(folder, name=NAME + '.app', bundle_identifier=IDENTIFIER,
                 version=tag[1:].partition('-')[0], info_plist={'LSUIElement': True})
