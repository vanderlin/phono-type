"""Icon study sheet: variations of the Sayo disc mark, each shown large and at 32/16px.

Run:  uv run python packaging/icon_study.py   ->  packaging/build/icon_study.png
"""
import math
from pathlib import Path

from AppKit import (
    NSBezierPath, NSBitmapImageRep, NSColor, NSDeviceRGBColorSpace, NSEvenOddWindingRule,
    NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSGraphicsContext,
    NSMakeRect, NSPNGFileType, NSString,
)

OUT = Path(__file__).parent / "build" / "icon_study.png"

BLACK = NSColor.blackColor()
WHITE = NSColor.whiteColor()
GRAY = NSColor.colorWithCalibratedWhite_alpha_(0.933, 1)

# name, params. Defaults = the current icon.
BASE = dict(hole=0.2, dot=0.1, dot_at=0.9, line=0.012, lines=True, corner="tl",
            tile=GRAY, fg=BLACK, ring=None, hole_dx=0.0, frame="corner", center_dot=False,
            scale=0.33)
VARIANTS = [
    ("A  Original", {}),
    ("B  Bigger hole", dict(hole=0.32)),
    ("C  Heavier lines", dict(line=0.045)),
    ("D  Bold dot", dict(dot=0.16, dot_at=0.84, line=0.03)),
    ("E  Inverted", dict(tile=BLACK, fg=WHITE)),
    ("F  No lines", dict(lines=False, dot=0.13, dot_at=0.95)),
    ("G  Top-right", dict(corner="tr")),
    ("H  Full frame", dict(frame="full", line=0.025)),
    ("I  Ring (linear)", dict(ring=0.09, line=0.03)),
    ("J  Offset hole", dict(hole=0.22, hole_dx=0.38)),
    ("K  Solid center", dict(hole=0.34, center_dot=True)),
    ("L  Compact", dict(scale=0.27, dot=0.14, dot_at=0.86, line=0.035, hole=0.26)),
]


def circle(cx, cy, r):
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))


def draw_icon(x, y, size, p):
    """Draw one icon tile with its bottom-left at (x, y), `size` points square."""
    B, S = x + size * 100 / 1024, size * 824 / 1024
    rad = size * 185 / 1024
    p["tile"].set()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(B, B - x + y, S, S), rad, rad).fill()
    by = y + size * 100 / 1024
    R = S * p["scale"]
    cx, cy = B + S / 2, by + S / 2
    sx = -1 if p["corner"] == "tl" else 1   # which side the corner dot sits on
    lw = max(0.6, R * p["line"])
    p["fg"].set()

    # Disc (solid, or ring) with its hole.
    if p["ring"]:
        ring = circle(cx, cy, R)
        ring.appendBezierPath_(circle(cx, cy, R * (1 - p["ring"])))
        ring.setWindingRule_(NSEvenOddWindingRule)
        ring.fill()
        circle(cx, cy, R * p["hole"] * 0.6).fill()
    else:
        disc = circle(cx, cy, R)
        disc.appendBezierPath_(circle(cx + p["hole_dx"] * R, cy, R * p["hole"]))
        disc.setWindingRule_(NSEvenOddWindingRule)
        disc.fill()
        if p["center_dot"]:
            circle(cx, cy, R * p["hole"] * 0.42).fill()

    # Corner dot.
    circle(cx + sx * p["dot_at"] * R, cy + p["dot_at"] * R, p["dot"] * R).fill()

    # Hairlines.
    if p["lines"]:
        if p["frame"] == "full":
            fr = NSBezierPath.bezierPathWithRect_(NSMakeRect(cx - R + lw / 2, cy - R + lw / 2, 2 * R - lw, 2 * R - lw))
            fr.setLineWidth_(lw)
            fr.stroke()
        else:
            top_x0 = cx + min(sx * p["dot_at"] * R, 0)
            NSBezierPath.fillRect_(NSMakeRect(top_x0, cy + R - lw, p["dot_at"] * R, lw))
            side_x = cx - R if sx < 0 else cx + R - lw
            NSBezierPath.fillRect_(NSMakeRect(side_x, cy, lw, p["dot_at"] * R))


def text(s, x, y, size, color, bold=False):
    font = NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)
    NSString.stringWithString_(s).drawAtPoint_withAttributes_(
        (x, y), {NSFontAttributeName: font, NSForegroundColorAttributeName: color})


def main():
    cols, rows = 4, math.ceil(len(VARIANTS) / 4)
    cell_w, cell_h, big = 380, 470, 300
    margin, header = 50, 120
    W, H = margin * 2 + cols * cell_w, header + rows * cell_h + margin
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, W, H, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    WHITE.set()
    NSBezierPath.fillRect_(NSMakeRect(0, 0, W, H))
    ink2 = NSColor.colorWithCalibratedWhite_alpha_(0.45, 1)

    text("Sayo — icon study", margin, H - 70, 30, BLACK, bold=True)
    text("Each variation shown at full size, then at 32px and 16px.", margin, H - 100, 16, ink2)

    for i, (name, over) in enumerate(VARIANTS):
        p = {**BASE, **over}
        c, r = i % cols, i // cols
        x0 = margin + c * cell_w
        y_top = H - header - r * cell_h
        draw_icon(x0, y_top - big, big, p)
        # small sizes, drawn at actual pixel size
        sy = y_top - big - 50
        draw_icon(x0 + 40, sy, 32, p)
        draw_icon(x0 + 92, sy + 8, 16, p)
        text("32", x0 + 46, sy - 18, 11, ink2)
        text("16", x0 + 92, sy - 18, 11, ink2)
        text(name, x0 + 40, sy - 52, 17, BLACK, bold=True)

    NSGraphicsContext.restoreGraphicsState()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(str(OUT), True)
    print(OUT)


if __name__ == "__main__":
    main()
