"""The Sayo mark: a disc with a center hole, and a dot set in the top-left corner of the
disc's bounding square, joined to the disc by two hairlines along the top and left
edges. All geometry is relative to the disc radius R, centered on (cx, cy).

    disc         radius 1.0
    hole         radius 0.2 (transparent)
    corner dot   center (-0.9, +0.9), radius 0.1  (touches the top and left edges)
    hairlines    top:  y=+1, x from -0.9 to 0     (ends where it meets the disc)
                 left: x=-1, y from +0.9 to 0
Drawn in code so the app icon, menu bar glyph and dashboard logo always match."""
from AppKit import (
    NSBezierPath, NSBitmapImageRep, NSColor, NSDeviceRGBColorSpace, NSEvenOddWindingRule,
    NSGraphicsContext, NSImage, NSMakeRect, NSPNGFileType,
)

HOLE, DOT, DOT_AT = 0.2, 0.1, 0.9


def _circle(cx, cy, r):
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))


def draw_mark(cx, cy, R, line, hole=HOLE, dot=DOT, dot_at=DOT_AT, lines=True):
    """Fill the mark in the current color. AppKit is y-up, so 'top' is +y.
    The keyword overrides give an optically adjusted version for tiny sizes."""
    disc = _circle(cx, cy, R)
    disc.appendBezierPath_(_circle(cx, cy, R * hole))
    disc.setWindingRule_(NSEvenOddWindingRule)  # punches the hole through
    disc.fill()

    _circle(cx - dot_at * R, cy + dot_at * R, dot * R).fill()

    if lines:
        # Hairlines as thin rects whose outer edge sits exactly on the bounding square.
        NSBezierPath.fillRect_(NSMakeRect(cx - DOT_AT * R, cy + R - line, DOT_AT * R, line))
        NSBezierPath.fillRect_(NSMakeRect(cx - R, cy, line, DOT_AT * R))


def menubar_image() -> NSImage:
    """18pt template image for the status bar (macOS tints it for light/dark)."""
    size = 18.0
    img = NSImage.alloc().initWithSize_((size, size))
    img.lockFocus()
    NSColor.blackColor().set()
    # Small-size version: bigger hole and dot, dot spaced off the disc, no hairlines.
    R, dot, dot_at = 6.6, 0.17, 1.08
    left = dot_at + dot  # how far the dot reaches past the disc center, in R
    cx = size / 2 + (left - 1) * R / 2
    cy = size / 2 - (left - 1) * R / 2
    draw_mark(cx, cy, R, line=0, hole=0.3, dot=dot, dot_at=dot_at, lines=False)
    img.unlockFocus()
    img.setTemplate_(True)
    return img


def render_icon_png(path: str, px: int = 1024) -> None:
    """App icon on the macOS icon grid (824px body in a 1024 canvas): light tile, black mark."""
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(ctx)

    u = px / 1024.0
    B, S, radius = 100 * u, 824 * u, 185 * u
    NSColor.colorWithCalibratedWhite_alpha_(0.933, 1).set()  # #eeeeee
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        NSMakeRect(B, B, S, S), radius, radius).fill()

    NSColor.blackColor().set()
    R = S * 0.33
    draw_mark(B + S / 2, B + S / 2, R, line=max(1.0, R * 0.012))

    NSGraphicsContext.restoreGraphicsState()
    rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(path, True)
