import gi

gi.require_version('Gtk', '3.0')

from .dialogs import OnboardingDialog, SettingsDialog

__all__ = ['SettingsDialog', 'OnboardingDialog']
