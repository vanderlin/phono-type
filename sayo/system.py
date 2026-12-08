"""macOS glue: frontmost app, selected text, pasting into any app, sounds, permissions.

Mac App Store edition (config.MAS): the App Sandbox allows the ListenEvent (Input
Monitoring) and PostEvent privileges but not the Accessibility API, and App Review has
rejected apps for merely calling AXIsProcessTrusted. So in that edition nothing here
touches AX*: the selection is read with ⌘C and the grants are checked with the
CGPreflight*/CGRequest* event-access calls.
"""
import time

from AppKit import (
    NSPasteboard, NSPasteboardItem, NSPasteboardTypeString, NSSound, NSWorkspace,
)
from Quartz import (
    CGEventCreateKeyboardEvent, CGEventPost, CGEventSetFlags, CGPreflightListenEventAccess,
    CGPreflightPostEventAccess, CGRequestListenEventAccess, CGRequestPostEventAccess,
    kCGEventFlagMaskCommand, kCGHIDEventTap,
)

from . import config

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
    if config.MAS:  # never call the AX API in the sandboxed edition
        return post_access(prompt)
    from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

    return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: prompt}))


def listen_access(prompt: bool = False) -> bool:
    """Input Monitoring: needed for the listen-only hotkey tap."""
    if CGPreflightListenEventAccess():
        return True
    return bool(CGRequestListenEventAccess()) if prompt else False


def post_access(prompt: bool = False) -> bool:
    """The narrow 'post keyboard events' grant (listed under Accessibility): ⌘V and ⌘C."""
    if CGPreflightPostEventAccess():
        return True
    return bool(CGRequestPostEventAccess()) if prompt else False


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


def paste_text(text: str, restore: bool = True, auto_paste: bool = True) -> bool:
    """Insert text at the cursor of whatever app is focused, via the clipboard + Cmd-V.

    Returns False when the text was only copied (auto-paste off, or the MAS edition
    without the post-event grant); the caller then tells the user to press ⌘V.
    """
    if config.MAS and auto_paste and not post_access():
        auto_paste = False
    pb = NSPasteboard.generalPasteboard()
    if not auto_paste:
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)  # keep it: the user pastes it
        return False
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
    return True


def selected_text() -> str | None:
    """Text selected in the focused app: Accessibility first, Cmd-C as a fallback.
    The MAS edition uses only Cmd-C, and only with the post-event grant."""
    if config.MAS:
        return _copy_selection() if post_access() else None
    from ApplicationServices import (
        AXUIElementCopyAttributeValue, AXUIElementCreateSystemWide,
        kAXFocusedUIElementAttribute, kAXSelectedTextAttribute,
    )

    try:
        sysw = AXUIElementCreateSystemWide()
        err, focused = AXUIElementCopyAttributeValue(sysw, kAXFocusedUIElementAttribute, None)
        if err == 0 and focused is not None:
            err, sel = AXUIElementCopyAttributeValue(focused, kAXSelectedTextAttribute, None)
            if err == 0 and sel:
                return str(sel)
    except Exception as e:  # noqa: BLE001
        print(f"[sayo] AX selection failed: {e}")
    return _copy_selection()


def _copy_selection() -> str | None:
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
