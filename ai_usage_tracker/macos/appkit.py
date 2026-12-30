"""AppKit objects confined to the host application's main thread."""

import AppKit as ak
import objc
from Foundation import NSAttributedString, NSData, NSMutableAttributedString, NSObject

from ..portable import ServiceUnavailable
from . import Frame, NAMES
from .icons import candidates


class AUTMenuTarget(NSObject):
    @objc.typedSelector(b'v@:@')
    def invoke_(self, sender):
        callback = self.actions.get(sender.keyEquivalent())
        if callback:
            try:
                callback()
            except (OSError, RuntimeError):
                ak.NSBeep()


def _image(provider: str, frame: Frame):
    appearance = frame.appearance
    for raw in candidates(provider, appearance['icon_paths'].get(provider)):
        data = NSData.dataWithBytes_length_(raw, len(raw))
        image = ak.NSImage.alloc().initWithData_(data)
        if image is not None and image.isValid():
            # Preserve source pixels; AppKit chooses backing scale at draw time.
            size = max(8, min(18, appearance['icon_size']))
            image.setSize_((size, size))
            return image
    return None


def _title(frame: Frame, images):
    style = frame.appearance
    size = max(9, min(16, style['font_size']))
    title = NSMutableAttributedString.alloc().initWithString_('')

    def text(value: str, highlighted: bool = False) -> None:
        attrs = {ak.NSFontAttributeName: ak.NSFont.monospacedDigitSystemFontOfSize_weight_(
            size, ak.NSFontWeightMedium), ak.NSForegroundColorAttributeName:
            ak.NSColor.systemOrangeColor() if highlighted else ak.NSColor.labelColor()}
        title.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(value, attrs))

    if not frame.strip:
        text('AI')
    for index, reading in enumerate(frame.strip):
        if index:
            text(' ' * max(1, min(6, round(style['provider_gap'] / 4))))
        image = images.get(reading.provider)
        if image is not None:
            attachment = ak.NSTextAttachment.new()
            attachment.setImage_(image)
            side = image.size().width
            attachment.setBounds_(((0, (size * .7 - side) / 2), (side, side)))
            title.appendAttributedString_(NSAttributedString.attributedStringWithAttachment_(attachment))
            text(' ' * min(4, round(style['icon_gap'] / 4)))
        else:
            text(NAMES[reading.provider][:2] + ' ')
        text(reading.value.text, reading.value.highlight and style['highlight_burn'])
    return title


class StatusBar:
    def __init__(self) -> None:
        app = ak.NSApplication.sharedApplication()
        accessory = ak.NSApplicationActivationPolicyAccessory
        if app.activationPolicy() != accessory:
            if not app.setActivationPolicy_(accessory) or app.activationPolicy() != accessory:
                raise ServiceUnavailable('Cannot activate menu bar mode')
        self.target = AUTMenuTarget.new()
        self.target.actions = {}
        self.menu = ak.NSMenu.new()
        self.menu.setAutoenablesItems_(False)
        self.bar = ak.NSStatusBar.systemStatusBar()
        self.item = self.bar.statusItemWithLength_(ak.NSVariableStatusItemLength)
        if self.item is None:
            raise ServiceUnavailable('Cannot create menu bar item')
        self.structure = ()
        try:
            self.item.setMenu_(self.menu)
            self.item.button().setTitle_('AI')
        except (objc.error, RuntimeError, AttributeError):
            self.bar.removeStatusItem_(self.item)
            raise

    def show(self, frame: Frame) -> None:
        images = {row.provider: _image(row.provider, frame) for row in frame.rows
                  if row.provider and frame.appearance['show_icons']}
        button = self.item.button()
        button.setAttributedTitle_(_title(frame, images))
        button.setToolTip_(frame.tooltip)
        button.setAccessibilityLabel_(frame.tooltip)
        # Preserve keyboard selection during ordinary live updates.
        structure = tuple((bool(row.title), row.provider, row.key) for row in frame.rows)
        if structure != self.structure:
            self.menu.removeAllItems()
            for row in frame.rows:
                if not row.title:
                    self.menu.addItem_(ak.NSMenuItem.separatorItem())
                    continue
                item = ak.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    row.title, 'invoke:' if row.action else None, row.key)
                item.setEnabled_(bool(row.action))
                if row.action:
                    item.setTarget_(self.target)
                    item.setKeyEquivalentModifierMask_(ak.NSEventModifierFlagCommand)
                elif not row.provider:
                    item.setIndentationLevel_(1)
                self.menu.addItem_(item)
            self.structure = structure
        self.target.actions = {row.key: row.action for row in frame.rows if row.action}
        for index, row in enumerate(frame.rows):
            if row.title:
                item = self.menu.itemAtIndex_(index)
                item.setTitle_(row.title)
                if row.provider:
                    item.setImage_(images.get(row.provider))

    def close(self) -> None:
        self.target.actions.clear()
        try:
            self.item.setMenu_(None)
            self.menu.removeAllItems()
        finally:
            self.bar.removeStatusItem_(self.item)
