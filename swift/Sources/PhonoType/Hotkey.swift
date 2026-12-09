import AppKit
import CoreGraphics

/// A shortcut: {"type": "modifier"|"key", "key": keycode, "mods": flags}, as stored in the database.
struct Binding: Equatable {
    var type: String
    var key: Int
    var mods: Int

    init(type: String, key: Int, mods: Int) { self.type = type; self.key = key; self.mods = mods }
    init?(_ any: Any?) {
        guard let d = any as? [String: Any], let t = d["type"] as? String, let k = asInt(d["key"]) else { return nil }
        type = t; key = k; mods = asInt(d["mods"]) ?? 0
    }
    var dict: [String: Any] { ["type": type, "key": key, "mods": mods] }
}

/// Global shortcuts via a Quartz event tap (sayo/hotkey.py).
///   dictate     hold to talk; tap Space while holding, or double-tap, to lock hands-free
///   command     hold to talk; edits the selected text (or writes new text)
///   hands_free  press once to start, press again to finish
/// Esc cancels.
final class Hotkey {
    static let SHIFT = 0x20000, CTRL = 0x40000, OPT = 0x80000, CMD = 0x100000, FN = 0x800000
    static let ALL = SHIFT | CTRL | OPT | CMD | FN
    /// modifier keycode -> (device "is down" bit, generic flag it sets)
    static let modKeys: [Int: (Int, Int)] = [
        63: (0x800000, FN), 55: (0x08, CMD), 54: (0x10, CMD), 58: (0x20, OPT), 61: (0x40, OPT),
        59: (0x01, CTRL), 62: (0x2000, CTRL), 56: (0x02, SHIFT), 60: (0x04, SHIFT),
    ]
    static let kcSpace = 49, kcEsc = 53

    static let keyNames: [Int: String] = [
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
    ]
    static let modSymbols: [(Int, String)] = [(FN, "fn"), (CTRL, "⌃"), (OPT, "⌥"), (SHIFT, "⇧"), (CMD, "⌘")]

    static func label(_ b: Binding?) -> String {
        guard let b else { return "Not set" }
        var parts = modSymbols.filter { b.mods & $0.0 != 0 }.map { $0.1 }
        parts.append(keyNames[b.key] ?? "Key \(b.key)")
        return parts.joined(separator: " + ")
    }

    enum State { case idle, hold, locked }

    var shortcuts: [String: Binding] = [:]
    var minHold = 0.25, doubleTap = 0.35
    let listenOnly: Bool
    var onStart: (_ command: Bool, _ locked: Bool) -> Void = { _, _ in }
    var onStop: () -> Void = {}
    var onCancel: (_ quiet: Bool) -> Void = { _ in }
    var onLock: () -> Void = {}
    var onCommand: () -> Void = {}

    private(set) var state = State.idle
    private var active: String?
    private var holdKey: Int?
    private var pressingKC = 0
    private var pressedAt = 0.0
    private var lastTapUp = 0.0
    private var swallowUp = Set<Int>()
    private var capture: ((Binding?) -> Void)?
    private var capMod: Binding?
    private var tap: CFMachPort?

    init(listenOnly: Bool = false) { self.listenOnly = listenOnly }

    private static func now() -> Double { ProcessInfo.processInfo.systemUptime }

    func install() -> Bool {
        let mask = (1 << CGEventType.flagsChanged.rawValue) | (1 << CGEventType.keyDown.rawValue) | (1 << CGEventType.keyUp.rawValue)
        let me = Unmanaged.passUnretained(self).toOpaque()
        guard let t = CGEvent.tapCreate(
            tap: .cgSessionEventTap, place: .headInsertEventTap,
            options: listenOnly ? .listenOnly : .defaultTap, eventsOfInterest: CGEventMask(mask),
            callback: { _, type, event, refcon in
                let h = Unmanaged<Hotkey>.fromOpaque(refcon!).takeUnretainedValue()
                return h.handle(type, event)
            }, userInfo: me) else { return false }
        tap = t
        let src = CFMachPortCreateRunLoopSource(nil, t, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), src, .commonModes)
        CGEvent.tapEnable(tap: t, enable: true)
        return true
    }

    func reset() { state = .idle; active = nil; holdKey = nil }

    func startCapture(_ cb: @escaping (Binding?) -> Void) { reset(); capMod = nil; capture = cb }
    func cancelCapture() { capture = nil }

    // MARK: matching
    private var bindings: [(String, Binding)] {
        ["command", "hands_free", "dictate"].compactMap { n in shortcuts[n].map { (n, $0) } }
    }

    private func matchModifier(_ kc: Int, _ mods: Int) -> String? {
        var best: (String, Binding)?
        for (n, b) in bindings where b.type == "modifier" && b.key == kc && (mods & b.mods) == b.mods {
            if best == nil || b.mods.nonzeroBitCount > best!.1.mods.nonzeroBitCount { best = (n, b) }
        }
        return best?.0
    }

    private func matchKey(_ kc: Int, _ flags: Int) -> String? {
        let mods = flags & (Hotkey.ALL & ~Hotkey.FN)  // F-keys and arrows set fn on their own
        return bindings.first { $0.1.type == "key" && $0.1.key == kc && ($0.1.mods & ~Hotkey.FN) == mods }?.0
    }

    // MARK: events
    private func press(_ name: String, _ now: Double) {
        active = name
        holdKey = pressingKC
        pressedAt = now
        switch name {
        case "hands_free": state = .locked; onStart(false, true)
        case "command": state = .hold; onStart(true, false)
        default:
            let locked = (now - lastTapUp) < doubleTap
            state = locked ? .locked : .hold
            onStart(false, locked)
        }
    }

    /// Clicking the pill: start hands-free when idle, finish when recording.
    func click() {
        let now = Hotkey.now()
        if state == .idle {
            active = "hands_free"; holdKey = nil; pressedAt = now; state = .locked
            onStart(false, true)
        } else if state == .locked {
            state = .idle; active = nil
            onStop()
        }
    }

    private func release(_ now: Double) {
        let name = active
        state = .idle; active = nil
        if now - pressedAt < minHold {
            if name == "dictate" { lastTapUp = now }
            onCancel(true)
        } else {
            onStop()
        }
    }

    private func finishLocked(_ now: Double) {
        if now - pressedAt > 0.15 { state = .idle; active = nil; onStop() }
    }

    private func handle(_ type: CGEventType, _ event: CGEvent) -> Unmanaged<CGEvent>? {
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
            return Unmanaged.passUnretained(event)
        }
        let pass = Unmanaged.passUnretained(event)
        let kc = Int(event.getIntegerValueField(.keyboardEventKeycode))
        let flags = Int(event.flags.rawValue)
        let now = Hotkey.now()
        pressingKC = kc

        if capture != nil { return handleCapture(type, kc, flags) }

        if type == .flagsChanged {
            guard let mk = Hotkey.modKeys[kc] else { return pass }
            let down = flags & mk.0 != 0
            let mods = flags & Hotkey.ALL & ~mk.1
            if down {
                switch state {
                case .idle:
                    if let n = matchModifier(kc, mods) { press(n, now) }
                case .locked:
                    if kc == holdKey { finishLocked(now) }
                case .hold where active == "dictate":
                    // Adding the Command Mode keys mid-hold switches modes.
                    if let c = shortcuts["command"], c.type == "modifier" {
                        let held = flags & Hotkey.ALL
                        let sameKey = c.key == holdKey && c.mods != 0 && (held & c.mods) == c.mods
                        let newKey = c.key == kc && (mods & c.mods) == c.mods
                        if sameKey || newKey { active = "command"; onCommand() }
                    }
                default: break
                }
            } else if state == .hold && kc == holdKey {
                release(now)
            }
            return pass
        }

        if type == .keyDown {
            if state != .idle && kc == Hotkey.kcEsc {
                reset()
                onCancel(false)
                swallowUp.insert(kc)
                return listenOnly ? pass : nil
            }
            if state == .hold && kc == Hotkey.kcSpace && active == "dictate" && !listenOnly {
                state = .locked
                onLock()
                swallowUp.insert(kc)
                return nil
            }
            if let n = matchKey(kc, flags) {
                if event.getIntegerValueField(.keyboardEventAutorepeat) != 0 { return listenOnly ? pass : nil }
                if state == .idle { press(n, now) } else if state == .locked { finishLocked(now) }
                swallowUp.insert(kc)
                return listenOnly ? pass : nil
            }
            if state == .hold, let b = shortcuts[active ?? ""], b.type == "modifier" {
                // The modifier is being used for a normal shortcut (e.g. fn+←).
                reset()
                onCancel(true)
            }
            return pass
        }

        if type == .keyUp && swallowUp.contains(kc) {
            swallowUp.remove(kc)
            if state == .hold && kc == holdKey { release(now) }
            return listenOnly ? pass : nil
        }
        return pass
    }

    private func handleCapture(_ type: CGEventType, _ kc: Int, _ flags: Int) -> Unmanaged<CGEvent>? {
        guard let cb = capture else { return nil }
        if type == .flagsChanged, let (dev, own) = Hotkey.modKeys[kc] {
            if flags & dev != 0 {
                capMod = Binding(type: "modifier", key: kc, mods: flags & Hotkey.ALL & ~own)
            } else if let m = capMod, m.key == kc {
                capture = nil
                DispatchQueue.main.async { cb(m) }
            }
            return nil
        }
        if type == .keyDown {
            capture = nil
            let b: Binding? = (kc == Hotkey.kcEsc && flags & (Hotkey.ALL & ~Hotkey.FN) == 0)
                ? nil : Binding(type: "key", key: kc, mods: flags & (Hotkey.ALL & ~Hotkey.FN))
            DispatchQueue.main.async { cb(b) }
            swallowUp.insert(kc)
            return nil
        }
        return nil
    }
}
