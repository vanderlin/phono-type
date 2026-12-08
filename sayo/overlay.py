"""Floating pill at the bottom of the screen: tiny when idle, live waveform while
listening, pulsing dots while processing. Never takes focus or mouse clicks."""
import math
import time

import objc
from AppKit import (
    NSBackingStoreBuffered, NSBezierPath, NSColor, NSMakeRect, NSPanel, NSScreen,
    NSStatusWindowLevel, NSTimer, NSView, NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
)

SIZES = {"idle": (40, 8), "active": (132, 36), "processing": (76, 36)}
ACCENT = {
    "listening": (1.0, 1.0, 1.0),
    "locked": (1.0, 1.0, 1.0),
    "command": (0.72, 0.6, 1.0),
    "processing": (1.0, 1.0, 1.0),
    "error": (1.0, 0.42, 0.4),
}
BARS = 18


class PillView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(PillView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.state = "idle"
        self.levels_source = None
        self.smoothed = [0.0] * BARS
        return self

    def isFlipped(self):
        return False

    def tick_(self, _timer):
        if self.state in ("listening", "locked", "command") and self.levels_source is not None:
            lv = list(self.levels_source)[-BARS:]
            lv = [0.0] * (BARS - len(lv)) + lv
            self.smoothed = [s * 0.55 + v * 0.45 for s, v in zip(self.smoothed, lv)]
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        b = self.bounds()
        w, h = b.size.width, b.size.height
        r = h / 2
        if self.state == "idle":
            NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.45).set()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r).fill()
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.35).set()
            p = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0.5, 0.5, w - 1, h - 1), r, r)
            p.setLineWidth_(1.0)
            p.stroke()
            return

        NSColor.colorWithCalibratedWhite_alpha_(0.06, 0.94).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r).fill()
        NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.14).set()
        border = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0.5, 0.5, w - 1, h - 1), r - 0.5, r - 0.5)
        border.setLineWidth_(1.0)
        border.stroke()

        cr, cg, cb = ACCENT.get(self.state, (1, 1, 1))
        t = time.monotonic()

        if self.state == "processing":
            for i in range(3):
                a = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 6 - i * 0.9))
                NSColor.colorWithCalibratedRed_green_blue_alpha_(cr, cg, cb, a).set()
                x = w / 2 + (i - 1) * 12
                NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 3, h / 2 - 3, 6, 6)).fill()
            return

        if self.state == "error":
            NSColor.colorWithCalibratedRed_green_blue_alpha_(cr, cg, cb, 1).set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(w / 2 - 4, h / 2 - 4, 8, 8)).fill()
            return

        left = 18
        if self.state == "locked":
            pulse = 0.6 + 0.4 * (0.5 + 0.5 * math.sin(t * 4))
            NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.3, 0.3, pulse).set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(12, h / 2 - 4, 8, 8)).fill()
            left = 28
        elif self.state == "command":
            NSColor.colorWithCalibratedRed_green_blue_alpha_(cr, cg, cb, 1).set()
            star = NSBezierPath.bezierPath()
            cx, cy = 16, h / 2
            star.moveToPoint_((cx, cy + 5))
            star.lineToPoint_((cx + 1.5, cy + 1.5))
            star.lineToPoint_((cx + 5, cy))
            star.lineToPoint_((cx + 1.5, cy - 1.5))
            star.lineToPoint_((cx, cy - 5))
            star.lineToPoint_((cx - 1.5, cy - 1.5))
            star.lineToPoint_((cx - 5, cy))
            star.lineToPoint_((cx - 1.5, cy + 1.5))
            star.closePath()
            star.fill()
            left = 28

        right = 16
        span = w - left - right
        step = span / BARS
        bw = max(2.0, step * 0.5)
        for i, v in enumerate(self.smoothed):
            idle_wiggle = 0.06 + 0.04 * math.sin(t * 5 + i * 0.7)
            bh = 3 + (h - 14) * max(v, idle_wiggle)
            x = left + i * step + (step - bw) / 2
            NSColor.colorWithCalibratedRed_green_blue_alpha_(cr, cg, cb, 0.92).set()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(x, (h - bh) / 2, bw, bh), bw / 2, bw / 2).fill()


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
            self.view.smoothed = [0.0] * BARS
            self._place("active")
        self.panel.orderFrontRegardless()
        self.view.setNeedsDisplay_(True)
