"""Floating pill at the bottom of the screen, drawn like the icon: a small record (disc
and hole) with a hairline running out of it. Idle, the record is still and the line is
flat. While you talk the record turns and the line becomes your voice, a single wave
that leaves the record and fades out to the right. Never takes focus or mouse clicks."""
import math
import time

import objc
from AppKit import (
    NSBackingStoreBuffered, NSBezierPath, NSColor, NSMakeRect, NSPanel, NSScreen,
    NSStatusWindowLevel, NSTimer, NSView, NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
)

SIZES = {"idle": (64, 24), "active": (168, 36), "processing": (168, 36)}
HISTORY = 40          # loudness samples spread along the line, newest at the record
WHITE = (0.95, 0.95, 0.95)


def _white(a=1.0):
    return NSColor.colorWithCalibratedWhite_alpha_(WHITE[0], a)


def _circle(cx, cy, r):
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))


# Drawing helpers: plain functions, since PyObjC would read view methods named
# with underscores as Objective-C selectors.
def _record(view, cx, cy, r, ring=False, turning=False):
    if ring:   # Command Mode: the record as an outline
        p = _circle(cx, cy, r - 0.75)
        p.setLineWidth_(1.5)
        _white().set()
        p.stroke()
        _circle(cx, cy, r * 0.24).fill()
    else:
        _white().set()
        _circle(cx, cy, r).fill()
        NSColor.colorWithCalibratedWhite_alpha_(0.06, 1).set()
        _circle(cx, cy, r * 0.24).fill()
    if turning:   # a mark on the label so you can see it turn
        mx, my = cx + r * 0.62 * math.cos(view.angle), cy + r * 0.62 * math.sin(view.angle)
        (_white() if ring else NSColor.colorWithCalibratedWhite_alpha_(0.06, 1)).set()
        _circle(mx, my, max(1.0, r * 0.11)).fill()

def _line(view, x0, x1, cy, alpha=0.4):
    _white(alpha).set()
    NSBezierPath.fillRect_(NSMakeRect(x0, cy - 0.5, x1 - x0, 1.0))

def _wave(view, x0, x1, cy, amp_max, t):
    """One continuous hairline. Loudness history sets the height along the line
    (newest next to the record); it fades out toward the far end."""
    n = int(x1 - x0)
    path = NSBezierPath.bezierPath()
    path.setLineWidth_(1.4)
    path.setLineJoinStyle_(1)  # round
    for i in range(n + 1):
        u = i / n                                    # 0 at the record, 1 at the end
        k = u * (HISTORY - 1)
        j = int(k)
        lv = view.smoothed[j] + (view.smoothed[min(j + 1, HISTORY - 1)] - view.smoothed[j]) * (k - j)
        env = math.sin(math.pi * min(1.0, u * 1.15 + 0.04)) ** 0.6 * (1 - 0.55 * u)
        a = amp_max * env * max(lv, 0.035)
        y = cy + a * math.sin(i * 0.42 - t * 11)
        (path.moveToPoint_ if i == 0 else path.lineToPoint_)((x0 + i, y))
    _white(0.95).set()
    path.stroke()


class PillView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(PillView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.state = "idle"
        self.levels_source = None
        self.smoothed = [0.0] * HISTORY
        self.angle = 0.0
        self.last = time.monotonic()
        return self

    def isFlipped(self):
        return False

    def tick_(self, _timer):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        speed = {"listening": 3.2, "locked": 3.2, "command": 3.2, "processing": 9.0}.get(self.state, 0)
        self.angle = (self.angle - speed * dt) % (2 * math.pi)
        if self.state in ("listening", "locked", "command") and self.levels_source is not None:
            lv = list(self.levels_source)[-HISTORY:][::-1]          # newest first
            lv = lv + [0.0] * (HISTORY - len(lv))
            self.smoothed = [s * 0.6 + v * 0.4 for s, v in zip(self.smoothed, lv)]
        if self.state != "idle":
            self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        b = self.bounds()
        w, h = b.size.width, b.size.height
        r = h / 2
        NSColor.colorWithCalibratedWhite_alpha_(0.06, 0.94 if self.state != "idle" else 0.78).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r).fill()
        _white(0.14).set()
        border = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0.5, 0.5, w - 1, h - 1), r - 0.5, r - 0.5)
        border.setLineWidth_(1.0)
        border.stroke()

        cy = h / 2
        rr = h * 0.31                # record radius
        cx = r                       # record sits in the left cap
        x0, x1 = cx + rr + 5, w - r + 2
        t = time.monotonic()

        if self.state == "idle":
            _record(self, cx, cy, rr)
            _line(self, x0, x1, cy)
            return
        if self.state == "processing":
            _record(self, cx, cy, rr, turning=True)
            _line(self, x0, x1, cy, 0.25)
            # a bead travels along the line while it works
            u = (t * 0.9) % 1.0
            _white(0.95).set()
            _circle(x0 + (x1 - x0) * u, cy, 2.2).fill()
            return
        if self.state == "error":
            _record(self, cx, cy, rr)
            on = 0.5 + 0.5 * math.sin(t * 8)
            _line(self, x0, x1, cy, 0.2 + 0.6 * on)
            return

        locked = self.state == "locked"
        end = x1 - (10 if locked else 0)
        _record(self, cx, cy, rr, ring=self.state == "command", turning=True)
        _wave(self, x0, end, cy, h * 0.36, t)
        if locked:   # hands-free: a solid dot holds the end of the line
            _white().set()
            _circle(x1 - 2, cy, 3.2).fill()


class Overlay:
    """Must be created and driven on the main thread."""

    def __init__(self, levels_source, show_idle=True):
        self.show_idle = show_idle
        w, h = SIZES["active"]
        self.panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, w, h),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        p = self.panel
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setLevel_(NSStatusWindowLevel)
        p.setIgnoresMouseEvents_(True)
        p.setHidesOnDeactivate_(False)
        p.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary)
        self.view = PillView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        self.view.levels_source = levels_source
        p.setContentView_(self.view)
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 60, self.view, "tick:", None, True)
        self.set_state("idle")

    def _place(self, size_key):
        w, h = SIZES[size_key]
        screen = NSScreen.mainScreen() or NSScreen.screens()[0]
        vf = screen.visibleFrame()
        x = vf.origin.x + (vf.size.width - w) / 2
        y = vf.origin.y + 14
        self.panel.setFrame_display_animate_(NSMakeRect(x, y, w, h), True, False)

    def set_state(self, state: str):
        self.view.state = state
        if state == "idle":
            if not self.show_idle:
                self.panel.orderOut_(None)
                return
            self._place("idle")
        elif state in ("processing", "error"):
            self._place("processing")
        else:
            self.view.smoothed = [0.0] * HISTORY
            self._place("active")
        self.panel.orderFrontRegardless()
        self.view.setNeedsDisplay_(True)
