"""Style exploration: the Sayo mark (disc + hole + corner dot + hairlines) in many styles.

Run:  uv run python packaging/icon_styles.py   ->  packaging/build/icon_styles.png
Geometry is in units of the disc radius R around (cx, cy); AppKit is y-up.
"""
import math
import random
from pathlib import Path

from AppKit import (
    NSAffineTransform, NSBezierPath, NSBitmapImageRep, NSColor, NSDeviceRGBColorSpace,
    NSEvenOddWindingRule, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
    NSGradient, NSGraphicsContext, NSMakeRect, NSPNGFileType, NSShadow, NSString,
)

OUT = Path(__file__).parent / "build" / "icon_styles.png"
HOLE, DOT, DOT_AT = 0.2, 0.1, 0.9


def C(hex_, a=1.0):
    h = hex_.lstrip("#")
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(
        int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)


def circle(cx, cy, r):
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))


def disc_path(cx, cy, R, hole=HOLE):
    p = circle(cx, cy, R)
    p.appendBezierPath_(circle(cx, cy, R * hole))
    p.setWindingRule_(NSEvenOddWindingRule)
    return p


def dot_path(cx, cy, R, dot=DOT, at=DOT_AT):
    return circle(cx - at * R, cy + at * R, dot * R)


def lines(cx, cy, R, lw, color):
    color.set()
    NSBezierPath.fillRect_(NSMakeRect(cx - DOT_AT * R, cy + R - lw, DOT_AT * R, lw))
    NSBezierPath.fillRect_(NSMakeRect(cx - R, cy, lw, DOT_AT * R))


def shadow(dx, dy, blur, color):
    s = NSShadow.alloc().init()
    s.setShadowOffset_((dx, dy))
    s.setShadowBlurRadius_(blur)
    s.setShadowColor_(color)
    s.set()


class G:
    """save/restore graphics state as a context manager"""
    def __enter__(self):
        NSGraphicsContext.saveGraphicsState()

    def __exit__(self, *a):
        NSGraphicsContext.restoreGraphicsState()


# ---------------------------------------------------------------- styles
# Each style draws inside the tile. Args: tile rect (x, y, s), tile path, center, R.

def flat(bg, fg, line=True):
    def draw(x, y, s, tile, cx, cy, R):
        bg.set(); tile.fill()
        fg.set(); disc_path(cx, cy, R).fill(); dot_path(cx, cy, R).fill()
        if line:
            lines(cx, cy, R, R * 0.014, fg)
    return draw


def paper(x, y, s, tile, cx, cy, R):
    C("#f2ebdd").set(); tile.fill()
    with G():
        shadow(0, -R * 0.05, R * 0.08, C("#000000", 0.28))
        C("#1d1b18").set(); disc_path(cx, cy, R).fill(); dot_path(cx, cy, R).fill()
    lines(cx, cy, R, R * 0.012, C("#1d1b18"))


def vinyl(x, y, s, tile, cx, cy, R):
    NSGradient.alloc().initWithStartingColor_endingColor_(C("#2a2a2e"), C("#0c0c0e")).drawInBezierPath_angle_(tile, -90)
    NSGradient.alloc().initWithColors_([C("#2b2b2b"), C("#0a0a0a"), C("#1c1c1c")]) \
        .drawInBezierPath_relativeCenterPosition_(circle(cx, cy, R), (0, 0))
    for k in range(10):  # grooves
        g = circle(cx, cy, R * (0.42 + k * 0.055)); g.setLineWidth_(0.8)
        C("#ffffff", 0.07).set(); g.stroke()
    with G():  # sheen
        circle(cx, cy, R).addClip()
        NSGradient.alloc().initWithColors_([C("#ffffff", 0), C("#ffffff", 0.10), C("#ffffff", 0)]) \
            .drawInRect_angle_(NSMakeRect(cx - R, cy - R, 2 * R, 2 * R), 45)
    C("#ff5a3c").set(); circle(cx, cy, R * 0.36).fill()           # label
    C("#0c0c0e").set(); circle(cx, cy, R * 0.07).fill()           # spindle hole
    C("#ff5a3c").set(); dot_path(cx, cy, R).fill()
    lines(cx, cy, R, R * 0.014, C("#ff5a3c"))


def glass(x, y, s, tile, cx, cy, R):
    NSGradient.alloc().initWithStartingColor_endingColor_(C("#dfe4ea"), C("#f8f9fb")).drawInBezierPath_angle_(tile, 90)
    with G():
        shadow(0, -R * 0.12, R * 0.22, C("#1b2a40", 0.35))
        C("#1b2230").set(); disc_path(cx, cy, R).fill()
    with G():
        disc_path(cx, cy, R).addClip()
        NSGradient.alloc().initWithColors_([C("#5a6b85"), C("#1b2230"), C("#0d1118")]) \
            .drawInBezierPath_relativeCenterPosition_(circle(cx, cy, R), (-0.45, 0.55))
        NSGradient.alloc().initWithStartingColor_endingColor_(C("#ffffff", 0.35), C("#ffffff", 0)) \
            .drawInBezierPath_angle_(circle(cx - R * 0.15, cy + R * 0.35, R * 0.75), -90)
    with G():
        shadow(0, -R * 0.04, R * 0.06, C("#1b2a40", 0.4))
        NSGradient.alloc().initWithStartingColor_endingColor_(C("#0d1118"), C("#5a6b85")).drawInBezierPath_angle_(dot_path(cx, cy, R), 90)
    lines(cx, cy, R, R * 0.012, C("#1b2230", 0.8))


def neon(x, y, s, tile, cx, cy, R):
    C("#07060d").set(); tile.fill()
    for color, blur in ((C("#ff2bd6"), R * 0.18), (C("#ff2bd6"), R * 0.06)):
        with G():
            shadow(0, 0, blur, color)
            p = circle(cx, cy, R * 0.97); p.setLineWidth_(R * 0.05); C("#ffd6f6").set(); p.stroke()
            h = circle(cx, cy, R * HOLE); h.setLineWidth_(R * 0.04); h.stroke()
    with G():
        shadow(0, 0, R * 0.15, C("#2bf0ff"))
        C("#c9fbff").set(); dot_path(cx, cy, R, dot=0.09).fill()
        p = NSBezierPath.bezierPath(); p.setLineWidth_(R * 0.025)
        p.moveToPoint_((cx - DOT_AT * R + R * 0.1, cy + R)); p.lineToPoint_((cx - R * 0.05, cy + R))
        p.moveToPoint_((cx - R, cy + DOT_AT * R - R * 0.1)); p.lineToPoint_((cx - R, cy + R * 0.05))
        C("#c9fbff").set(); p.stroke()


def duotone(x, y, s, tile, cx, cy, R):
    C("#ff5a1f").set(); tile.fill()
    C("#13204a").set(); disc_path(cx, cy, R, hole=0.24).fill(); dot_path(cx, cy, R, dot=0.12).fill()
    lines(cx, cy, R, R * 0.03, C("#13204a"))


def swiss(x, y, s, tile, cx, cy, R):
    C("#ffffff").set(); tile.fill()
    C("#000000", 0.08).set()  # grid
    step = R / 4
    for i in range(-8, 9):
        NSBezierPath.fillRect_(NSMakeRect(cx + i * step, y, 0.6, s))
        NSBezierPath.fillRect_(NSMakeRect(x, cy + i * step, s, 0.6))
    with G():
        tile.addClip()
    C("#e3241b").set(); disc_path(cx, cy, R).fill()
    C("#000000").set(); dot_path(cx, cy, R, dot=0.12).fill()
    lines(cx, cy, R, R * 0.02, C("#000000"))


def stripes70s(x, y, s, tile, cx, cy, R):
    C("#f4e7cf").set(); tile.fill()
    colors = [C("#5a2d17"), C("#c2491d"), C("#ee8a1f"), C("#f6c14b")]
    with G():
        disc_path(cx, cy, R, hole=0.24).addClip()
        band = 2 * R / 12
        for i in range(12):
            colors[i % 4].set()
            NSBezierPath.fillRect_(NSMakeRect(cx - R, cy - R + i * band, 2 * R, band + 0.5))
    C("#5a2d17").set(); dot_path(cx, cy, R, dot=0.12).fill()
    lines(cx, cy, R, R * 0.025, C("#5a2d17"))


def inside(px, py):
    """Is the normalized point part of the mark? Used by pixel/halftone styles."""
    d = math.hypot(px, py)
    if 0.3 <= d <= 1.0:
        return True
    if math.hypot(px + 0.9, py - 0.9) <= 0.16:
        return True
    if py > 0.9 and -0.95 <= px <= 0 and d > 0.9:
        return True
    if px < -0.9 and 0 <= py <= 0.95 and d > 0.9:
        return True
    return False


def pixel(x, y, s, tile, cx, cy, R):
    C("#d8f0c8").set(); tile.fill()
    n = 17
    span = 2.2 * R
    cell = span / n
    C("#14361f").set()
    for i in range(n):
        for j in range(n):
            px = -1.1 + (i + 0.5) * 2.2 / n
            py = -1.1 + (j + 0.5) * 2.2 / n
            if inside(px, py):
                NSBezierPath.fillRect_(NSMakeRect(cx - span / 2 + i * cell + 0.6, cy - span / 2 + j * cell + 0.6, cell - 1.2, cell - 1.2))


def halftone(x, y, s, tile, cx, cy, R):
    C("#f5f1ea").set(); tile.fill()
    n = 24
    step = 2.2 * R / n
    C("#1a1a1a").set()
    for i in range(n):
        for j in range(n):
            px = -1.1 + (i + 0.5) * 2.2 / n
            py = -1.1 + (j + 0.5) * 2.2 / n
            d = math.hypot(px, py)
            if inside(px, py) or d <= 1.0:
                if 0.3 <= d <= 1.0:
                    r = step * 0.5 * (0.35 + 0.65 * (1 - abs(d - 0.65) / 0.35 * 0.6))
                elif d < 0.3:
                    continue
                else:
                    r = step * 0.42
                circle(cx + px * R, cy + py * R, max(0.8, r)).fill()


def emboss(x, y, s, tile, cx, cy, R):
    C("#e4e6ea").set(); tile.fill()
    for dx, dy, col in ((-R * 0.05, R * 0.05, C("#ffffff", 0.9)), (R * 0.06, -R * 0.06, C("#a3a9b4", 0.7))):
        with G():
            shadow(dx, dy, R * 0.12, col)
            C("#e4e6ea").set(); disc_path(cx, cy, R).fill(); dot_path(cx, cy, R, dot=0.12).fill()
    with G():
        circle(cx, cy, R * HOLE).addClip()
        NSGradient.alloc().initWithStartingColor_endingColor_(C("#c9cdd4"), C("#eef0f3")).drawInRect_angle_(
            NSMakeRect(cx - R, cy - R, 2 * R, 2 * R), 90)
    lines(cx, cy, R, R * 0.012, C("#b9bec7"))


def blueprint(x, y, s, tile, cx, cy, R):
    C("#1d4fa3").set(); tile.fill()
    with G():
        tile.addClip()
        C("#ffffff", 0.10).set()
        step = s / 16
        for i in range(17):
            NSBezierPath.fillRect_(NSMakeRect(x + i * step, y, 0.6, s))
            NSBezierPath.fillRect_(NSMakeRect(x, y + i * step, s, 0.6))
    guide = NSBezierPath.bezierPathWithRect_(NSMakeRect(cx - R, cy - R, 2 * R, 2 * R))
    guide.setLineWidth_(0.8); guide.setLineDash_count_phase_([4, 3], 2, 0)
    C("#ffffff", 0.45).set(); guide.stroke()
    ax = NSBezierPath.bezierPath(); ax.setLineWidth_(0.6); ax.setLineDash_count_phase_([2, 3], 2, 0)
    ax.moveToPoint_((cx - R * 1.15, cy)); ax.lineToPoint_((cx + R * 1.15, cy))
    ax.moveToPoint_((cx, cy - R * 1.15)); ax.lineToPoint_((cx, cy + R * 1.15)); ax.stroke()
    C("#ffffff").set()
    for p, w in ((circle(cx, cy, R), 2.2), (circle(cx, cy, R * HOLE), 1.6), (dot_path(cx, cy, R), 1.6)):
        p.setLineWidth_(w); p.stroke()
    lines(cx, cy, R, 1.6, C("#ffffff"))


def soundrings(x, y, s, tile, cx, cy, R):
    C("#111111").set(); tile.fill()
    C("#f2f1ee").set()
    for k, rr in enumerate((0.34, 0.52, 0.70, 0.88)):
        p = circle(cx, cy, R * rr); p.setLineWidth_(R * 0.075 * (1 - k * 0.12)); p.stroke()
    circle(cx, cy, R * 0.14).fill()
    dot_path(cx, cy, R, dot=0.1).fill()
    lines(cx, cy, R, R * 0.016, C("#f2f1ee"))


def clay(x, y, s, tile, cx, cy, R):
    NSGradient.alloc().initWithStartingColor_endingColor_(C("#c9b8f5"), C("#e9e0ff")).drawInBezierPath_angle_(tile, 90)
    with G():
        shadow(0, -R * 0.1, R * 0.25, C("#5b3fb0", 0.35))
        C("#7a5be6").set(); disc_path(cx, cy, R).fill()
    with G():
        disc_path(cx, cy, R).addClip()
        NSGradient.alloc().initWithColors_([C("#b9a5ff"), C("#7a5be6"), C("#5a3dc4")]) \
            .drawInBezierPath_relativeCenterPosition_(circle(cx, cy, R), (-0.4, 0.5))
    with G():
        shadow(0, -R * 0.04, R * 0.08, C("#5b3fb0", 0.4))
        C("#ffd36b").set(); dot_path(cx, cy, R, dot=0.13).fill()
    lines(cx, cy, R, R * 0.014, C("#5a3dc4", 0.7))


def brutalist(x, y, s, tile, cx, cy, R):
    C("#ffe14d").set(); tile.fill()
    off = R * 0.09
    C("#000000").set()
    disc_path(cx + off, cy - off, R).fill()  # hard offset shadow
    C("#ffffff").set(); disc_path(cx, cy, R).fill()
    b = circle(cx, cy, R); b.setLineWidth_(R * 0.06); C("#000000").set(); b.stroke()
    h = circle(cx, cy, R * HOLE); h.setLineWidth_(R * 0.06); h.stroke()
    dot_path(cx, cy, R, dot=0.13).fill()
    lines(cx, cy, R, R * 0.05, C("#000000"))


STYLES = [
    ("Flat — light", flat(C("#eeeeee"), C("#000000"))),
    ("Flat — dark", flat(C("#0d0d0d"), C("#f4f4f2"))),
    ("Paper cut", paper),
    ("Vinyl", vinyl),
    ("Glass", glass),
    ("Neon", neon),
    ("Duotone", duotone),
    ("Swiss", swiss),
    ("70s stripes", stripes70s),
    ("Pixel", pixel),
    ("Halftone", halftone),
    ("Embossed", emboss),
    ("Blueprint", blueprint),
    ("Sound rings", soundrings),
    ("Clay", clay),
    ("Brutalist", brutalist),
]


def draw_tile(x, y, size, style):
    B, S, rad = size * 100 / 1024, size * 824 / 1024, size * 185 / 1024
    tx, ty = x + B, y + B
    tile = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(tx, ty, S, S), rad, rad)
    with G():
        shadow(0, -size * 0.01, size * 0.03, C("#000000", 0.18))
        C("#ffffff").set(); tile.fill()
    with G():
        tile.addClip()
        R = S * 0.33
        style(tx, ty, S, tile, tx + S / 2, ty + S / 2, R)


def text(s, x, y, size, color, bold=False):
    font = NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)
    NSString.stringWithString_(s).drawAtPoint_withAttributes_(
        (x, y), {NSFontAttributeName: font, NSForegroundColorAttributeName: color})


def main():
    random.seed(4)
    cols = 4
    rows = math.ceil(len(STYLES) / cols)
    cell_w, cell_h, big = 380, 420, 320
    margin, header = 50, 120
    W, H = margin * 2 + cols * cell_w, header + rows * cell_h + margin
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, W, H, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    C("#fafaf8").set()
    NSBezierPath.fillRect_(NSMakeRect(0, 0, W, H))
    ink2 = C("#77736b")
    text("Sayo — style exploration", margin, H - 70, 30, C("#111111"), bold=True)
    text("One mark, sixteen treatments. Small previews are actual 32px.", margin, H - 100, 16, ink2)

    for i, (name, style) in enumerate(STYLES):
        c, r = i % cols, i // cols
        x0 = margin + c * cell_w
        top = H - header - r * cell_h
        draw_tile(x0, top - big, big, style)
        draw_tile(x0 + big - 40, top - big - 52, 32, style)
        text(f"{chr(65 + i)}  {name}", x0 + 26, top - big - 40, 17, C("#111111"), bold=True)

    NSGraphicsContext.restoreGraphicsState()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(str(OUT), True)
    print(OUT)


if __name__ == "__main__":
    main()
