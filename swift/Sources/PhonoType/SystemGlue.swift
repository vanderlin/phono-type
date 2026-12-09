import AppKit
import ApplicationServices
import Foundation

/// Frontmost app, selected text, pasting into any app, sounds, permissions (sayo/system.py).
enum SystemGlue {
    static let keyV: CGKeyCode = 9, keyC: CGKeyCode = 8
    static let transient = NSPasteboard.PasteboardType("org.nspasteboard.TransientType")

    static func frontmostApp() -> (name: String?, bundle: String?, pid: pid_t?) {
        let a = NSWorkspace.shared.frontmostApplication
        return (a?.localizedName, a?.bundleIdentifier, a?.processIdentifier)
    }

    static func copy(_ text: String) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
    }

    static func accessibilityTrusted(prompt: Bool) -> Bool {
        if Config.mas { return postAccess(prompt: prompt) }
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: prompt] as CFDictionary
        return AXIsProcessTrustedWithOptions(opts)
    }

    static func listenAccess(prompt: Bool) -> Bool {
        CGPreflightListenEventAccess() || (prompt && CGRequestListenEventAccess())
    }

    static func postAccess(prompt: Bool) -> Bool {
        CGPreflightPostEventAccess() || (prompt && CGRequestPostEventAccess())
    }

    static func press(_ key: CGKeyCode, flags: CGEventFlags = .maskCommand) {
        let src = CGEventSource(stateID: .combinedSessionState)
        for down in [true, false] {
            let ev = CGEvent(keyboardEventSource: src, virtualKey: key, keyDown: down)
            ev?.flags = flags
            ev?.post(tap: .cghidEventTap)
            usleep(8000)
        }
    }

    typealias Snapshot = [[NSPasteboard.PasteboardType: Data]]

    static func snapshot(_ pb: NSPasteboard) -> Snapshot {
        (pb.pasteboardItems ?? []).map { item in
            var d: [NSPasteboard.PasteboardType: Data] = [:]
            for t in item.types { if let v = item.data(forType: t) { d[t] = v } }
            return d
        }
    }

    static func restore(_ pb: NSPasteboard, _ items: Snapshot) {
        pb.clearContents()
        guard !items.isEmpty else { return }
        pb.writeObjects(items.map { d in
            let it = NSPasteboardItem()
            for (t, v) in d { it.setData(v, forType: t) }
            return it
        })
    }

    /// Insert text at the cursor of whatever app is focused (clipboard + ⌘V), then put the
    /// clipboard back. Returns false when it was only copied.
    static func paste(_ text: String, restore doRestore: Bool, autoPaste: Bool) -> Bool {
        var auto = autoPaste
        if Config.mas && auto && !postAccess(prompt: false) { auto = false }
        let pb = NSPasteboard.general
        if !auto { copy(text); return false }
        let saved = doRestore ? snapshot(pb) : nil
        pb.clearContents()
        pb.setString(text, forType: .string)
        pb.setString("", forType: transient)
        let ours = pb.changeCount
        press(keyV)
        if let saved {
            usleep(600_000)  // let the target app read the pasteboard first
            if pb.changeCount == ours { restore(pb, saved) }
        }
        return true
    }

    /// Text selected in the focused app: Accessibility first, ⌘C as a fallback.
    static func selectedText() -> String? {
        if Config.mas { return postAccess(prompt: false) ? copySelection() : nil }
        let sys = AXUIElementCreateSystemWide()
        var focused: CFTypeRef?
        if AXUIElementCopyAttributeValue(sys, kAXFocusedUIElementAttribute as CFString, &focused) == .success, let f = focused {
            var sel: CFTypeRef?
            if AXUIElementCopyAttributeValue(f as! AXUIElement, kAXSelectedTextAttribute as CFString, &sel) == .success,
               let s = sel as? String, !s.isEmpty {
                return s
            }
        }
        return copySelection()
    }

    static func copySelection() -> String? {
        let pb = NSPasteboard.general
        let saved = snapshot(pb)
        let before = pb.changeCount
        press(keyC)
        let deadline = Date().addingTimeInterval(0.3)
        while pb.changeCount == before && Date() < deadline { usleep(20000) }
        guard pb.changeCount != before else { return nil }
        let text = pb.string(forType: .string)
        restore(pb, saved)
        return (text?.isEmpty ?? true) ? nil : text
    }

    private static var sounds: [String: NSSound] = [:]
    static func play(_ name: String) {
        DispatchQueue.main.async {
            var s = sounds[name]
            if s == nil {
                s = NSSound(named: NSSound.Name(name))
                s?.volume = 0.35
                sounds[name] = s
            }
            s?.stop()
            s?.play()
        }
    }

    static func notify(_ message: String) {
        // Notification Center needs an authorized, signed app; a quiet log + the menu status
        // stays reliable for an ad-hoc build. Also shown as the pill's error state.
        log("notice: \(message)")
        DispatchQueue.main.async { AppState.shared?.showNotice(message) }
    }
}
