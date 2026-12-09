"""Global shortcuts via a Quartz event tap.

Three bindable actions:
  dictate     hold to talk, release to insert. While holding, tap Space to lock
              hands-free; double-tap also locks. Press again to finish.
  command     hold to talk; edits the selected text (or writes new text).
  hands_free  press once to start, press again to finish.
Esc cancels. A binding is {"type": "modifier"|"key", "key": keycode, "mods": flags}.

listen_only=True (Mac App Store edition): the tap only observes, which needs Input
Monitoring instead of Accessibility and works in the App Sandbox. Keys can't be swallowed
there, so Space-to-lock is off (it would type a space) and Esc / key shortcuts also reach
the frontmost app. Modifier shortcuts such as fn and fn+⌃ behave exactly the same.
"""
import time

from Quartz import (
    CFMachPortCreateRunLoopSource, CFRunLoopAddSource, CFRunLoopGetMain, CGEventGetFlags,
    CGEventGetIntegerValueField, CGEventMaskBit, CGEventTapCreate, CGEventTapEnable,
    kCFRunLoopCommonModes, kCGEventFlagsChanged, kCGEventKeyDown, kCGEventKeyUp,
    kCGEventTapDisabledByTimeout, kCGEventTapDisabledByUserInput, kCGEventTapOptionDefault,
    kCGEventTapOptionListenOnly, kCGHeadInsertEventTap, kCGKeyboardEventAutorepeat, kCGKeyboardEventKeycode,
    kCGSessionEventTap,
)

SHIFT, CTRL, OPT, CMD, FN = 0x20000, 0x40000, 0x80000, 0x100000, 0x800000
ALL_MODS = SHIFT | CTRL | OPT | CMD | FN

# Modifier keycode -> (device-specific "is down" bit, generic flag it sets)
MOD_KEYS = {
    63: (0x800000, FN),
    55: (0x08, CMD), 54: (0x10, CMD),
    58: (0x20, OPT), 61: (0x40, OPT),
    59: (0x01, CTRL), 62: (0x2000, CTRL),
    56: (0x02, SHIFT), 60: (0x04, SHIFT),
}
KC_SPACE, KC_ESC = 49, 53

KEY_NAMES = {
    63: "fn", 55: "Left ⌘", 54: "Right ⌘", 58: "Left ⌥", 61: "Right ⌥", 59: "Left ⌃",
    62: "Right ⌃", 56: "Left ⇧", 60: "Right ⇧", 49: "Space", 36: "Return", 48: "Tab",
    51: "Delete", 53: "Esc", 123: "←", 124: "→", 125: "↓", 126: "↑", 117: "⌦",
    115: "Home", 119: "End", 116: "Page Up", 121: "Page Down", 50: "`",
    122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6", 98: "F7", 100: "F8",
    101: "F9", 109: "F10", 103: "F11", 111: "F12", 105: "F13", 107: "F14", 113: "F15",
    106: "F16", 64: "F17", 79: "F18", 80: "F19", 90: "F20",
    0: "A", 11: "B", 8: "C", 2: "D", 14: "E", 3: "F", 5: "G", 4: "H", 34: "I", 38: "J",
    40: "K", 37: "L", 46: "M", 45: "N", 31: "O", 35: "P", 12: "Q", 15: "R", 1: "S",
    17: "T", 32: "U", 9: "V", 13: "W", 7: "X", 16: "Y", 6: "Z",
    29: "0", 18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6", 26: "7", 28: "8", 25: "9",
    27: "-", 24: "=", 33: "[", 30: "]", 42: "\\", 41: ";", 39: "'", 43: ",", 47: ".", 44: "/",
}
MOD_SYMBOLS = [(FN, "fn"), (CTRL, "⌃"), (OPT, "⌥"), (SHIFT, "⇧"), (CMD, "⌘")]


def label(binding) -> str:
    if not binding:
        return "Not set"
    parts = [sym for bit, sym in MOD_SYMBOLS if binding["mods"] & bit]
    parts.append(KEY_NAMES.get(binding["key"], f"Key {binding['key']}"))
    return " + ".join(parts)


IDLE, HOLD, LOCKED = "idle", "hold", "locked"


class Hotkey:
    def __init__(self, shortcuts, on_start, on_stop, on_cancel, on_lock, on_command,
                 min_hold=0.25, double_tap=0.35, listen_only=False):
        self.shortcuts = shortcuts
        self.listen_only = listen_only
        self.on_start, self.on_stop, self.on_cancel = on_start, on_stop, on_cancel
        self.on_lock, self.on_command = on_lock, on_command
        self.min_hold, self.double_tap = min_hold, double_tap
        self.state = IDLE
        self.active = None          # name of the binding that started the session
        self.hold_key = None        # keycode whose release ends a hold
        self._pressing_kc = None
        self.pressed_at = 0.0
        self.last_tap_up = 0.0
        self._swallow_up = set()
        self._capture = None        # callback while recording a new shortcut
        self._cap_mod = None
        self.tap = None

    # ---------------------------------------------------------------- setup
    def install(self) -> bool:
        mask = (CGEventMaskBit(kCGEventFlagsChanged) | CGEventMaskBit(kCGEventKeyDown)
                | CGEventMaskBit(kCGEventKeyUp))
        option = kCGEventTapOptionListenOnly if self.listen_only else kCGEventTapOptionDefault
        self.tap = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap,
                                    option, mask, self._callback, None)
        if self.tap is None:
            return False
        src = CFMachPortCreateRunLoopSource(None, self.tap, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), src, kCFRunLoopCommonModes)
        CGEventTapEnable(self.tap, True)
        return True

    def reset(self):
        self.state, self.active, self.hold_key = IDLE, None, None

    def capture(self, callback):
        """Record the next shortcut the user presses; callback(binding or None)."""
        self.reset()
        self._cap_mod = None
        self._capture = callback

    def cancel_capture(self):
        self._capture = None

    # ------------------------------------------------------------- matching
    def _bindings(self):
        for name in ("command", "hands_free", "dictate"):
            b = self.shortcuts.get(name)
            if b:
                yield name, b

    def _match_modifier(self, kc, mods):
        best = None
        for name, b in self._bindings():
            if b["type"] == "modifier" and b["key"] == kc and (mods & b["mods"]) == b["mods"]:
                if best is None or bin(b["mods"]).count("1") > bin(best[1]["mods"]).count("1"):
                    best = (name, b)
        return best[0] if best else None

    def _match_key(self, kc, flags):
        mods = flags & (ALL_MODS & ~FN)  # F-keys and arrows set fn on their own
        for name, b in self._bindings():
            if b["type"] == "key" and b["key"] == kc and (b["mods"] & ~FN) == mods:
                return name
        return None

    # --------------------------------------------------------------- events
    def _callback(self, proxy, etype, event, refcon):
        try:
            return self._handle(etype, event)
        except Exception as e:  # never let an exception kill the tap
            print(f"[sayo] hotkey error: {e}")
            return event

    def _press(self, name, now, is_key):
        self.active = name
        self.hold_key = self._pressing_kc
        self.pressed_at = now
        if name == "hands_free":
            self.state = LOCKED
            self.on_start(command=False, locked=True)
        elif name == "command":
            self.state = HOLD
            self.on_start(command=True, locked=False)
        else:
            locked = (now - self.last_tap_up) < self.double_tap
            self.state = LOCKED if locked else HOLD
            self.on_start(command=False, locked=locked)

    def click(self):
        """Clicking the pill: start hands-free when idle, finish when recording."""
        now = time.monotonic()
        if self.state == IDLE:
            self.active, self.hold_key, self.pressed_at = "hands_free", None, now
            self.state = LOCKED
            self.on_start(command=False, locked=True)
        elif self.state == LOCKED:
            self.state, self.active = IDLE, None
            self.on_stop()
        # while a key is held down, the key decides

    def _release(self, now):
        name = self.active
        self.state, self.active = IDLE, None
        if now - self.pressed_at < self.min_hold:
            if name == "dictate":
                self.last_tap_up = now
            self.on_cancel(quiet=True)
        else:
            self.on_stop()

    def _finish_locked(self, now):
        if now - self.pressed_at > 0.15:
            self.state, self.active = IDLE, None
            self.on_stop()

    def _handle(self, etype, event):
        if etype in (kCGEventTapDisabledByTimeout, kCGEventTapDisabledByUserInput):
            CGEventTapEnable(self.tap, True)
            return event

        kc = CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode)
        flags = CGEventGetFlags(event)
        now = time.monotonic()
        self._pressing_kc = kc

        if self._capture is not None:
            return self._handle_capture(etype, kc, flags)

        if etype == kCGEventFlagsChanged:
            mk = MOD_KEYS.get(kc)
            if mk is None:
                return event
            down = bool(flags & mk[0])
            mods = flags & ALL_MODS & ~mk[1]
            if down:
                if self.state == IDLE:
                    name = self._match_modifier(kc, mods)
                    if name:
                        self._press(name, now, is_key=False)
                elif self.state == LOCKED:
                    if kc == self.hold_key:
                        self._finish_locked(now)
                elif self.state == HOLD and self.active == "dictate":
                    # Adding the Command Mode keys mid-hold switches modes
                    # (fn then ⌃, or ⌃ then fn — whichever way it was recorded).
                    c = self.shortcuts.get("command")
                    held = flags & ALL_MODS
                    if c and c["type"] == "modifier":
                        same_key = c["key"] == self.hold_key and c["mods"] and (held & c["mods"]) == c["mods"]
                        new_key = c["key"] == kc and (mods & c["mods"]) == c["mods"]
                        if same_key or new_key:
                            self.active = "command"
                            self.on_command()
            else:
                if self.state == HOLD and kc == self.hold_key:
                    self._release(now)
            return event

        if etype == kCGEventKeyDown:
            if self.state != IDLE and kc == KC_ESC:
                self.reset()
                self.on_cancel(quiet=False)
                self._swallow_up.add(kc)
                return None
            if (self.state == HOLD and kc == KC_SPACE and self.active == "dictate"
                    and not self.listen_only):
                self.state = LOCKED
                self.on_lock()
                self._swallow_up.add(kc)
                return None
            name = self._match_key(kc, flags)
            if name:
                if CGEventGetIntegerValueField(event, kCGKeyboardEventAutorepeat):
                    return None
                if self.state == IDLE:
                    self._press(name, now, is_key=True)
                elif self.state == LOCKED:
                    self._finish_locked(now)
                self._swallow_up.add(kc)
                return None
            if self.state == HOLD:
                b = self.shortcuts.get(self.active)
                if b and b["type"] == "modifier":
                    # The modifier is being used for a normal shortcut (e.g. fn+←).
                    self.reset()
                    self.on_cancel(quiet=True)
            return event

        if etype == kCGEventKeyUp and kc in self._swallow_up:
            self._swallow_up.discard(kc)
            if self.state == HOLD and kc == self.hold_key:
                self._release(now)
            return None
        return event

    def _handle_capture(self, etype, kc, flags):
        cb = self._capture
        if etype == kCGEventFlagsChanged and kc in MOD_KEYS:
            dev, own = MOD_KEYS[kc]
            if flags & dev:
                # Remember the most recent modifier pressed; others held become required mods.
                self._cap_mod = {"type": "modifier", "key": kc, "mods": flags & ALL_MODS & ~own}
            elif self._cap_mod and self._cap_mod["key"] == kc:
                self._capture = None
                cb(self._cap_mod)
            return None
        if etype == kCGEventKeyDown:
            self._capture = None
            if kc == KC_ESC and not (flags & (ALL_MODS & ~FN)):
                cb(None)
            else:
                cb({"type": "key", "key": kc, "mods": flags & (ALL_MODS & ~FN)})
            self._swallow_up.add(kc)
            return None
        return None
