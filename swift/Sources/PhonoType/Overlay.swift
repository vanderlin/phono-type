import AppKit

/// The floating pill (sayo/overlay.py): a small record with a hairline running out of it.
/// Idle, the record is still and the line flat; while you talk the record turns and the
/// line becomes your voice. Click to toggle hands-free; drag to move (snaps to the nearest
/// side; Shift-drag places it anywhere). On the left and right sides it stands upright.
final class PillView: NSView {
    static let history = 40
    var state = "idle"
    var levels: () -> [Float] = { [] }
    var smoothed = [Float](repeating: 0, count: PillView.history)
    var angle: CGFloat = 0
    var vertical = false
    var onClick: (() -> Void)?
    var onDrop: ((Bool) -> Void)?
    var dragFrom: (NSPoint, NSPoint)?
    private var dragged = false

    override var isFlipped: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func mouseDown(with event: NSEvent) {
        dragFrom = (NSEvent.mouseLocation, window!.frame.origin)
        dragged = false
    }

    override func mouseDragged(with event: NSEvent) {
        guard let (m, o) = dragFrom else { return }
        let p = NSEvent.mouseLocation
        let dx = p.x - m.x, dy = p.y - m.y
        if !dragged && abs(dx) + abs(dy) < 4 { return }
        dragged = true
        window?.setFrameOrigin(NSPoint(x: o.x + dx, y: o.y + dy))
    }

    override func mouseUp(with event: NSEvent) {
        guard dragFrom != nil else { return }
        dragFrom = nil
        if dragged { onDrop?(event.modifierFlags.contains(.shift)) } else { onClick?() }
    }

    func tick(_ dt: CGFloat) {
        let speed: CGFloat = ["listening": 3.2, "locked": 3.2, "command": 3.2, "processing": 9.0][state] ?? 0
        angle = (angle - speed * dt).truncatingRemainder(dividingBy: 2 * .pi)
        if ["listening", "locked", "command"].contains(state) {
            var lv = Array(levels().suffix(PillView.history).reversed())
            lv += [Float](repeating: 0, count: PillView.history - lv.count)
            for i in 0 ..< PillView.history { smoothed[i] = smoothed[i] * 0.6 + lv[i] * 0.4 }
        }
        if state != "idle" { needsDisplay = true }
    }

    private func white(_ a: CGFloat = 1) -> NSColor { NSColor(calibratedWhite: 0.95, alpha: a) }
    private func circle(_ cx: CGFloat, _ cy: CGFloat, _ r: CGFloat) -> NSBezierPath {
        NSBezierPath(ovalIn: NSRect(x: cx - r, y: cy - r, width: 2 * r, height: 2 * r))
    }

    private func record(_ cx: CGFloat, _ cy: CGFloat, _ r: CGFloat, ring: Bool = false, turning: Bool = false) {
        let dark = NSColor(calibratedWhite: 0.06, alpha: 1)
        if ring {
            let p = circle(cx, cy, r - 0.75)
            p.lineWidth = 1.5
            white().set(); p.stroke()
            circle(cx, cy, r * 0.24).fill()
        } else {
            white().set(); circle(cx, cy, r).fill()
            dark.set(); circle(cx, cy, r * 0.24).fill()
        }
        if turning {
            let mx = cx + r * 0.62 * cos(angle), my = cy + r * 0.62 * sin(angle)
            (ring ? white() : dark).set()
            circle(mx, my, max(1, r * 0.11)).fill()
        }
    }

    private func line(_ x0: CGFloat, _ x1: CGFloat, _ cy: CGFloat, _ a: CGFloat = 0.4) {
        white(a).set()
        NSBezierPath.fill(NSRect(x: x0, y: cy - 0.5, width: x1 - x0, height: 1))
    }

    private func wave(_ x0: CGFloat, _ x1: CGFloat, _ cy: CGFloat, _ ampMax: CGFloat, _ t: CGFloat) {
        let n = Int(x1 - x0)
        guard n > 0 else { return }
        let path = NSBezierPath()
        path.lineWidth = 1.4
        path.lineJoinStyle = .round
        let H = PillView.history
        for i in 0 ... n {
            let u = CGFloat(i) / CGFloat(n)
            let k = u * CGFloat(H - 1)
            let j = Int(k)
            let a0 = CGFloat(smoothed[j]), a1 = CGFloat(smoothed[min(j + 1, H - 1)])
            let lv = a0 + (a1 - a0) * (k - CGFloat(j))
            let env = pow(sin(.pi * min(1, u * 1.15 + 0.04)), 0.6) * (1 - 0.55 * u)
            let a = ampMax * env * max(lv, 0.035)
            let y = cy + a * sin(CGFloat(i) * 0.42 - t * 11)
            let pt = NSPoint(x: x0 + CGFloat(i), y: y)
            if i == 0 { path.move(to: pt) } else { path.line(to: pt) }
        }
        white(0.95).set()
        path.stroke()
    }

    override func draw(_ dirtyRect: NSRect) {
        var b = bounds
        var w = b.width, h = b.height
        if vertical {
            // Against a side the pill stands upright: the horizontal pill turned a quarter.
            let tf = NSAffineTransform()
            tf.translateX(by: 0, yBy: h)
            tf.rotate(byDegrees: -90)
            tf.concat()
            (w, h) = (h, w)
            b = NSRect(x: 0, y: 0, width: w, height: h)
        }
        let r = h / 2
        NSColor(calibratedWhite: 0.06, alpha: state != "idle" ? 0.94 : 0.78).set()
        NSBezierPath(roundedRect: b, xRadius: r, yRadius: r).fill()
        white(0.14).set()
        let border = NSBezierPath(roundedRect: NSRect(x: 0.5, y: 0.5, width: w - 1, height: h - 1), xRadius: r - 0.5, yRadius: r - 0.5)
        border.lineWidth = 1
        border.stroke()

        let cy = h / 2, rr = h * 0.31, cx = r
        let x0 = cx + rr + 5, x1 = w - r + 2
        let t = CGFloat(ProcessInfo.processInfo.systemUptime)
        switch state {
        case "idle":
            record(cx, cy, rr); line(x0, x1, cy)
        case "processing":
            record(cx, cy, rr, turning: true); line(x0, x1, cy, 0.25)
            let u = (t * 0.9).truncatingRemainder(dividingBy: 1)
            white(0.95).set(); circle(x0 + (x1 - x0) * u, cy, 2.2).fill()
        case "error":
            record(cx, cy, rr)
            let on = 0.5 + 0.5 * sin(t * 8)
            line(x0, x1, cy, 0.2 + 0.6 * on)
        default:
            let locked = state == "locked"
            let end = x1 - (locked ? 10 : 0)
            record(cx, cy, rr, ring: state == "command", turning: true)
            wave(x0, end, cy, h * 0.36, t)
            if locked { white().set(); circle(x1 - 2, cy, 3.2).fill() }
        }
    }
}

/// The panel and its placement. Main thread only.
final class Overlay {
    static let edge: CGFloat = 14
    /// Against the left or right side the pill is smaller and sits closer to the wall.
    static let sideEdge: CGFloat = 4
    static let sideScale: CGFloat = 0.75
    static let sizes: [String: NSSize] = ["idle": NSSize(width: 64, height: 24), "active": NSSize(width: 168, height: 36),
                                          "processing": NSSize(width: 168, height: 36)]
    let panel: NSPanel
    let view: PillView
    var showIdle: Bool
    /// nil = bottom centre; ["edge": side, "t": 0..1]; ["free": [fx, fy]]
    var position: Any?
    var onMove: ((Any?) -> Void)?
    private var sizeKey = "idle"
    private var timer: Timer?
    private var lastTick = ProcessInfo.processInfo.systemUptime
    private var nextCheck = 0.0

    init(levels: @escaping () -> [Float], showIdle: Bool, position: Any?, onClick: @escaping () -> Void) {
        self.showIdle = showIdle
        self.position = position is NSNull ? nil : position
        let s = Overlay.sizes["active"]!
        panel = NSPanel(contentRect: NSRect(origin: .zero, size: s), styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.level = .statusBar
        panel.ignoresMouseEvents = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary]
        view = PillView(frame: NSRect(origin: .zero, size: s))
        view.levels = levels
        view.onClick = onClick
        panel.contentView = view
        view.onDrop = { [weak self] free in self?.dropped(free) }
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(timer!, forMode: .common)
        setState("idle")
    }

    private func tick() {
        let now = ProcessInfo.processInfo.systemUptime
        let dt = CGFloat(now - lastTick)
        lastTick = now
        if now >= nextCheck {
            // Opening the lid, plugging in a display or moving the Dock changes the screen
            // under the pill; check once a second.
            nextCheck = now + 1
            recenter()
        }
        view.tick(dt)
    }

    private var pos: [String: Any] {
        if let p = position as? [String: Any] { return p }
        if let l = position as? [Any] { return ["free": l] }  // older saved form
        return ["edge": "bottom", "t": 0.5]
    }

    private var isVertical: Bool { ["left", "right"].contains(pos["edge"] as? String ?? "") }

    private func screenFrame() -> NSRect { (NSScreen.main ?? NSScreen.screens[0]).visibleFrame }

    private func frame(_ key: String) -> NSRect {
        var s = Overlay.sizes[key]!
        if isVertical {
            s = NSSize(width: (s.height * Overlay.sideScale).rounded(), height: (s.width * Overlay.sideScale).rounded())
        }
        let vf = screenFrame()
        let (X, Y, W, H) = (vf.minX, vf.minY, vf.width, vf.height)
        var cx: CGFloat, cy: CGFloat
        if let free = pos["free"] as? [Any], free.count == 2 {
            cx = X + CGFloat(asDouble(free[0]) ?? 0.5) * W
            cy = Y + CGFloat(asDouble(free[1]) ?? 0.5) * H
        } else {
            let t = CGFloat(asDouble(pos["t"]) ?? 0.5), edge = pos["edge"] as? String ?? "bottom"
            if edge == "bottom" || edge == "top" {
                cx = X + t * W
                cy = edge == "bottom" ? Y + Overlay.edge + s.height / 2 : Y + H - Overlay.edge - s.height / 2
            } else {
                cy = Y + t * H
                cx = edge == "left" ? X + Overlay.sideEdge + s.width / 2 : X + W - Overlay.sideEdge - s.width / 2
            }
        }
        let x = min(max(cx - s.width / 2, X), X + W - s.width)
        let y = min(max(cy - s.height / 2, Y), Y + H - s.height)
        return NSRect(x: x.rounded(), y: y.rounded(), width: s.width, height: s.height)
    }

    private func dropped(_ free: Bool) {
        let vf = screenFrame()
        let f = panel.frame
        let r4 = { (v: CGFloat) in (Double(v) * 10000).rounded() / 10000 }
        let fx = min(max((f.midX - vf.minX) / vf.width, 0), 1)
        let fy = min(max((f.midY - vf.minY) / vf.height, 0), 1)
        if free {
            position = ["free": [r4(fx), r4(fy)]]
        } else {
            let d: [(String, CGFloat)] = [("left", fx * vf.width), ("right", (1 - fx) * vf.width),
                                          ("bottom", fy * vf.height), ("top", (1 - fy) * vf.height)]
            let edge = d.min { $0.1 < $1.1 }!.0
            var t = (edge == "bottom" || edge == "top") ? fx : fy
            if abs(t - 0.5) < 0.05 { t = 0.5 }
            let tr = r4(t)
            position = (edge == "bottom" && tr == 0.5) ? nil : ["edge": edge, "t": tr]
        }
        setFrame(frame(sizeKey), animate: true)
        onMove?(position)
    }

    private func setFrame(_ f: NSRect, animate: Bool = false) {
        view.vertical = isVertical
        panel.setFrame(f, display: true, animate: animate)
        view.needsDisplay = true
    }

    private func place(_ key: String) { sizeKey = key; setFrame(frame(key)) }

    private func recenter() {
        guard panel.isVisible, view.dragFrom == nil else { return }
        let want = frame(sizeKey)
        if panel.frame.integral != want { setFrame(want) }
    }

    func setState(_ s: String) {
        view.state = s
        switch s {
        case "idle":
            if !showIdle { panel.orderOut(nil); return }
            place("idle")
        case "processing", "error":
            place("processing")
        default:
            view.smoothed = [Float](repeating: 0, count: PillView.history)
            place("active")
        }
        panel.orderFrontRegardless()
        view.needsDisplay = true
    }
}
