"""macOS glue: frontmost app, selected text, pasting into any app, sounds, permissions."""
import time

from AppKit import (
    NSPasteboard, NSPasteboardItem, NSPasteboardTypeString, NSSound, NSWorkspace,
)
from ApplicationServices import (
    AXIsProcessTrustedWithOptions, AXUIElementCopyAttributeValue,
    AXUIElementCreateSystemWide, kAXFocusedUIElementAttribute, kAXSelectedTextAttribute,
    kAXTrustedCheckOptionPrompt,
)
from Quartz import (
    CGEventCreateKeyboardEvent, CGEventPost, CGEventSetFlags, kCGEventFlagMaskCommand,
    kCGHIDEventTap,
)

KEY_V, KEY_C = 9, 8
TRANSIENT = "org.nspasteboard.TransientType"  # tells clipboard managers to ignore us


def frontmost_app() -> tuple[str | None, str | None]:
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return None, None
    return app.localizedName(), app.bundleIdentifier()


def frontmost_pid() -> int | None:
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app is not None else None


def copy_text(text: str) -> None:
    """Put text on the clipboard (and leave it there) without pasting."""
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    pb.setString_forType_(text, NSPasteboardTypeString)


def accessibility_trusted(prompt: bool = True) -> bool:
    return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: prompt}))


def _press(keycode: int, flags=kCGEventFlagMaskCommand):
    for down in (True, False):
        ev = CGEventCreateKeyboardEvent(None, keycode, down)
        CGEventSetFlags(ev, flags)
        CGEventPost(kCGHIDEventTap, ev)
        time.sleep(0.008)


def _snapshot(pb):
    items = []
    for item in pb.pasteboardItems() or []:
        items.append({t: item.dataForType_(t) for t in item.types()})
    return items


def _restore(pb, items):
    pb.clearContents()
    if not items:
        return
    objs = []
    for d in items:
        it = NSPasteboardItem.alloc().init()
        for t, data in d.items():
            if data is not None:
                it.setData_forType_(data, t)
        objs.append(it)
    pb.writeObjects_(objs)


def paste_text(text: str, restore: bool = True) -> None:
    """Insert text at the cursor of whatever app is focused, via the clipboard + Cmd-V."""
    pb = NSPasteboard.generalPasteboard()
    saved = _snapshot(pb) if restore else None
    pb.clearContents()
    pb.setString_forType_(text, NSPasteboardTypeString)
    pb.setString_forType_("", TRANSIENT)
    ours = pb.changeCount()
    _press(KEY_V)
    if restore:
        time.sleep(0.6)  # let the target app read the pasteboard first (slow apps need longer)
        if pb.changeCount() == ours:
            _restore(pb, saved)


def selected_text() -> str | None:
    """Text selected in the focused app: Accessibility first, Cmd-C as a fallback."""
    try:
        sysw = AXUIElementCreateSystemWide()
        err, focused = AXUIElementCopyAttributeValue(sysw, kAXFocusedUIElementAttribute, None)
        if err == 0 and focused is not None:
            err, sel = AXUIElementCopyAttributeValue(focused, kAXSelectedTextAttribute, None)
            if err == 0 and sel:
                return str(sel)
    except Exception as e:  # noqa: BLE001
        print(f"[sayo] AX selection failed: {e}")

    pb = NSPasteboard.generalPasteboard()
    saved = _snapshot(pb)
    before = pb.changeCount()
    _press(KEY_C)
    deadline = time.time() + 0.3
    while pb.changeCount() == before and time.time() < deadline:
        time.sleep(0.02)
    text = pb.stringForType_(NSPasteboardTypeString) if pb.changeCount() != before else None
    if pb.changeCount() != before:
        _restore(pb, saved)
    return text or None


_sounds = {}


def play(name: str) -> None:
    s = _sounds.get(name)
    if s is None:
        s = NSSound.soundNamed_(name)
        if s is None:
            return
        s.setVolume_(0.35)
        _sounds[name] = s
    s.stop()
    s.play()
