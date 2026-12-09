import AppKit

/// The mark (sayo/brand.py): a disc with a center hole and a dot in the top-left corner of
/// its bounding square, joined to the disc by two hairlines. Geometry is relative to R.
enum Brand {
    static func circle(_ cx: CGFloat, _ cy: CGFloat, _ r: CGFloat) -> NSBezierPath {
        NSBezierPath(ovalIn: NSRect(x: cx - r, y: cy - r, width: 2 * r, height: 2 * r))
    }

    static func drawMark(_ cx: CGFloat, _ cy: CGFloat, _ R: CGFloat, line: CGFloat, hole: CGFloat = 0.2,
                         dot: CGFloat = 0.1, dotAt: CGFloat = 0.9, lines: Bool = true) {
        let disc = circle(cx, cy, R)
        disc.append(circle(cx, cy, R * hole))
        disc.windingRule = .evenOdd
        disc.fill()
        circle(cx - dotAt * R, cy + dotAt * R, dot * R).fill()
        if lines {
            NSBezierPath.fill(NSRect(x: cx - 0.9 * R, y: cy + R - line, width: 0.9 * R, height: line))
            NSBezierPath.fill(NSRect(x: cx - R, y: cy, width: line, height: 0.9 * R))
        }
    }

    /// 18 pt template image for the status bar.
    static func menubarImage() -> NSImage {
        let size: CGFloat = 18
        let img = NSImage(size: NSSize(width: size, height: size), flipped: false) { _ in
            NSColor.black.set()
            let R: CGFloat = 6.6, dot: CGFloat = 0.17, dotAt: CGFloat = 1.08
            let left = dotAt + dot
            drawMark(size / 2 + (left - 1) * R / 2, size / 2 - (left - 1) * R / 2, R, line: 0,
                     hole: 0.3, dot: dot, dotAt: dotAt, lines: false)
            return true
        }
        img.isTemplate = true
        return img
    }

    /// App icon PNG on the macOS grid (824 px body in a 1024 canvas).
    static func renderIcon(to path: String, px: Int = 1024) {
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                                   samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                   bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        let u = CGFloat(px) / 1024, B = 100 * u, S = 824 * u, radius = 185 * u
        NSColor(calibratedWhite: 0.933, alpha: 1).set()
        NSBezierPath(roundedRect: NSRect(x: B, y: B, width: S, height: S), xRadius: radius, yRadius: radius).fill()
        NSColor.black.set()
        let R = S * 0.33
        drawMark(B + S / 2, B + S / 2, R, line: max(1, R * 0.012))
        NSGraphicsContext.restoreGraphicsState()
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
}
