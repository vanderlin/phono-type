"""Floating pill at the bottom of the screen, drawn like the icon: a small record (disc
and hole) with a hairline running out of it. Idle, the record is still and the line is
flat. While you talk the record turns and the line becomes your voice, a single wave
that leaves the record and fades out to the right. Never takes focus or mouse clicks."""
import math
import time

import objc
from AppKit import (
    NSAffineTransform, NSBackingStoreBuffered, NSBezierPath, NSColor, NSEvent, NSEventModifierFlagShift, NSMakeRect, NSPanel, NSScreen,
    NSStatusWindowLevel, NSTimer, NSView, NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
)

EDGE = 14             # gap between the pill and a screen side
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
        self.next_check = 0.0
        self.recenter = None   # set by Overlay: keeps the pill centred when screens change
        self.on_click = None   # set by Overlay
        self.on_drop = None    # set by Overlay: the pill was dragged somewhere new
        self.drag_from = None
        self.vertical = False
        return self

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, event):
        self.drag_from = (NSEvent.mouseLocation(), self.window().frame().origin)
        self.dragged = False

    def mouseDragged_(self, event):
        if self.drag_from is None:
            return
        (mx, my), (ox, oy) = self.drag_from
        p = NSEvent.mouseLocation()
        dx, dy = p.x - mx, p.y - my
        if not self.dragged and abs(dx) + abs(dy) < 4:
            return
        self.dragged = True
        self.window().setFrameOrigin_((ox + dx, oy + dy))

    def mouseUp_(self, event):
        if self.drag_from is None:
            return
        self.drag_from = None
        if self.dragged:
            if self.on_drop is not None:
                self.on_drop(bool(event.modifierFlags() & NSEventModifierFlagShift))
        elif self.on_click is not None:
            self.on_click()

    def isFlipped(self):
        return False

    def tick_(self, _timer):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        if self.recenter is not None and now >= self.next_check:
            # Opening the lid, plugging in a display or moving the Dock changes the
            # screen under the pill; check once a second rather than only on state change.
            self.next_check = now + 1.0
            self.recenter()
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
        if self.vertical:
            # Against the left or right side the pill stands upright: draw the usual
            # horizontal pill turned a quarter, record at the top, line running down.
            tf = NSAffineTransform.transform()
            tf.translateXBy_yBy_(0, h)
            tf.rotateByDegrees_(-90)
            tf.concat()
            w, h = h, w
            b = NSMakeRect(0, 0, w, h)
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

    def __init__(self, levels_source, show_idle=True, position=None, on_click=None, on_move=None):
        self.show_idle = show_idle
        self.position = position     # [x, y] of the centre as fractions of the screen; None = bottom centre
        self.on_move = on_move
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
        p.setIgnoresMouseEvents_(False)   # click to start/stop, drag to move
        p.setBecomesKeyOnlyIfNeeded_(True)
        p.setHidesOnDeactivate_(False)
        p.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary)
        self.view = PillView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        self.view.levels_source = levels_source
        p.setContentView_(self.view)
        self.size_key = "idle"
        self.view.recenter = self._recenter
        self.view.on_click = on_click
        self.view.on_drop = self._dropped
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 60, self.view, "tick:", None, True)
        self.set_state("idle")

    # Where the pill sits (saved as the "pill_position" setting):
    #   None                          bottom centre (the default)
    #   {"edge": side, "t": 0..1}     against a screen side, t along that side
    #   {"free": [fx, fy]}            anywhere: its centre as fractions of the screen
    def _vertical(self):
        pos = self.position
        return isinstance(pos, dict) and pos.get("edge") in ("left", "right")

    def _frame(self, size_key):
        w, h = SIZES[size_key]
        if self._vertical():
            w, h = h, w
        screen = NSScreen.mainScreen() or NSScreen.screens()[0]
        vf = screen.visibleFrame()
        X, Y, W, H = vf.origin.x, vf.origin.y, vf.size.width, vf.size.height
        pos = self.position or {"edge": "bottom", "t": 0.5}
        if isinstance(pos, list):          # older saved form
            pos = {"free": pos}
        if "free" in pos:
            cx, cy = X + pos["free"][0] * W, Y + pos["free"][1] * H
        else:
            t, edge = pos.get("t", 0.5), pos.get("edge", "bottom")
            if edge in ("bottom", "top"):
                cx = X + t * W
                cy = Y + EDGE + h / 2 if edge == "bottom" else Y + H - EDGE - h / 2
            else:
                cy = Y + t * H
                cx = X + EDGE + w / 2 if edge == "left" else X + W - EDGE - w / 2
        x = min(max(cx - w / 2, X), X + W - w)
        y = min(max(cy - h / 2, Y), Y + H - h)
        return (round(x), round(y), w, h)

    def _dropped(self, free):
        """Shift-drag drops it anywhere; a plain drag snaps it to the nearest screen side."""
        screen = NSScreen.mainScreen() or NSScreen.screens()[0]
        vf = screen.visibleFrame()
        X, Y, W, H = vf.origin.x, vf.origin.y, vf.size.width, vf.size.height
        f = self.panel.frame()
        fx = min(max((f.origin.x + f.size.width / 2 - X) / W, 0.0), 1.0)
        fy = min(max((f.origin.y + f.size.height / 2 - Y) / H, 0.0), 1.0)
        if free:
            self.position = {"free": [round(fx, 4), round(fy, 4)]}
        else:
            # distance to each side, in points
            d = {"left": fx * W, "right": (1 - fx) * W, "bottom": fy * H, "top": (1 - fy) * H}
            edge = min(d, key=d.get)
            t = fx if edge in ("bottom", "top") else fy
            if abs(t - 0.5) < 0.05:        # drifts into the middle of the side
                t = 0.5
            t = round(t, 4)
            self.position = None if (edge == "bottom" and t == 0.5) else {"edge": edge, "t": t}
        self._set_frame(self._frame(self.size_key), animate=True)
        if self.on_move is not None:
            self.on_move(self.position)

    def _place(self, size_key):
        self.size_key = size_key
        self._set_frame(self._frame(size_key))

    def _set_frame(self, frame, animate=False):
        self.view.vertical = self._vertical()
        self.panel.setFrame_display_animate_(NSMakeRect(*frame), True, animate)
        self.view.setNeedsDisplay_(True)

    def _recenter(self):
        if not self.panel.isVisible() or self.view.drag_from is not None:
            return
        want = self._frame(self.size_key)
        f = self.panel.frame()
        have = (round(f.origin.x), round(f.origin.y), round(f.size.width), round(f.size.height))
        if have != want:
            self._set_frame(want)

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
