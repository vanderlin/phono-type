"""Dashboard window: a native window hosting a local web UI (WKWebView).

JS -> Python: window.webkit.messageHandlers.api.postMessage(JSON {id, method, args})
Python -> JS: window.__reply(id, result, error) and window.__event(name, payload)
"""
import json
import traceback
from pathlib import Path

import objc
from AppKit import (
    NSApplication, NSApplicationActivationPolicyAccessory, NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered, NSColor, NSMakeRect, NSMenu, NSMenuItem, NSView, NSViewHeightSizable,
    NSViewMinYMargin, NSViewWidthSizable, NSWindow, NSWindowStyleMaskClosable,
    NSWindowStyleMaskFullSizeContentView, NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable, NSWindowStyleMaskTitled, NSWindowTitleHidden,
)
from Foundation import NSURL, NSObject
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

from . import config

UI_DIR = Path(__file__).parent / "ui"
WKScriptMessageHandler = objc.protocolNamed("WKScriptMessageHandler")


class _Bridge(NSObject, protocols=[WKScriptMessageHandler]):
    def userContentController_didReceiveScriptMessage_(self, controller, message):
        self.owner._on_message(message.body())


class _WindowDelegate(NSObject):
    def windowWillClose_(self, note):
        self.owner._on_close()


class _DragStrip(NSView):
    """Invisible strip over the top of the web view so the window can be dragged."""

    def mouseDown_(self, event):
        if event.clickCount() == 2:
            self.window().performZoom_(None)
        else:
            self.window().performWindowDragWithEvent_(event)


def install_main_menu():
    """Needed for ⌘C/⌘V/⌘A in text fields and ⌘W/⌘Q while the window is open."""
    bar = NSMenu.alloc().init()

    def submenu(title, items):
        top = NSMenuItem.alloc().init()
        menu = NSMenu.alloc().initWithTitle_(title)
        for t, sel, key in items:
            if t is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            menu.addItemWithTitle_action_keyEquivalent_(t, sel, key)
        top.setSubmenu_(menu)
        bar.addItem_(top)

    n = config.DISPLAY_NAME
    submenu(n, [(f"Hide {n}", "hide:", "h"), (None, None, None), (f"Quit {n}", "terminate:", "q")])
    submenu("Edit", [("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), (None, None, None),
                     ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
                     ("Select All", "selectAll:", "a")])
    submenu("Window", [("Close", "performClose:", "w"), ("Minimize", "performMiniaturize:", "m")])
    NSApplication.sharedApplication().setMainMenu_(bar)


class Dashboard:
    def __init__(self, api):
        self.api = api  # object with api_<method>(**args) callables
        self.window = None
        self.webview = None
        self.ready = False

    # ---------------------------------------------------------------- window
    def _build(self):
        style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
                 | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskFullSizeContentView)
        w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1040, 700), style, NSBackingStoreBuffered, False)
        w.setTitle_(config.DISPLAY_NAME)
        w.setTitlebarAppearsTransparent_(True)
        w.setTitleVisibility_(NSWindowTitleHidden)
        w.setMinSize_((820, 560))
        w.setReleasedWhenClosed_(False)
        w.setFrameAutosaveName_("SayoDashboard")
        w.setBackgroundColor_(NSColor.windowBackgroundColor())
        w.center()

        self._delegate = _WindowDelegate.alloc().init()
        self._delegate.owner = self
        w.setDelegate_(self._delegate)

        cfg = WKWebViewConfiguration.alloc().init()
        ucc = WKUserContentController.alloc().init()
        self._bridge = _Bridge.alloc().init()
        self._bridge.owner = self
        ucc.addScriptMessageHandler_name_(self._bridge, "api")
        cfg.setUserContentController_(ucc)

        content = w.contentView()
        frame = content.bounds()
        wv = WKWebView.alloc().initWithFrame_configuration_(frame, cfg)
        wv.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        wv.setValue_forKey_(False, "drawsBackground")
        content.addSubview_(wv)

        strip = _DragStrip.alloc().initWithFrame_(
            NSMakeRect(0, frame.size.height - 28, frame.size.width, 28))
        strip.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        content.addSubview_(strip)

        index = UI_DIR / "index.html"
        wv.loadFileURL_allowingReadAccessToURL_(
            NSURL.fileURLWithPath_(str(index)), NSURL.fileURLWithPath_(str(UI_DIR)))
        self.window, self.webview = w, wv

    def show(self):
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
        install_main_menu()
        if self.window is None:
            self._build()
        elif self.ready:
            self.emit("refresh", {})
        self.window.makeKeyAndOrderFront_(None)
        app.activateIgnoringOtherApps_(True)

    @property
    def visible(self):
        return self.window is not None and self.window.isVisible()

    def _on_close(self):
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    # ---------------------------------------------------------------- bridge
    def _on_message(self, body):
        try:
            msg = json.loads(str(body))
        except (TypeError, json.JSONDecodeError):
            return
        mid, method, args = msg.get("id"), msg.get("method", ""), msg.get("args") or {}
        if method == "ready":
            self.ready = True
        fn = getattr(self.api, f"api_{method}", None)
        if fn is None:
            self._reply(mid, None, f"unknown method {method}")
            return
        try:
            self._reply(mid, fn(**args), None)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._reply(mid, None, str(e))

    def _js(self, code):
        if self.webview is not None:
            self.webview.evaluateJavaScript_completionHandler_(code, None)

    def _reply(self, mid, result, error):
        self._js(f"window.__reply({json.dumps(mid)}, {json.dumps(result, default=str)}, "
                 f"{json.dumps(error)})")

    def emit(self, name, payload):
        """Push an event to the page (no-op when the window isn't open)."""
        if self.ready and self.visible:
            self._js(f"window.__event({json.dumps(name)}, {json.dumps(payload, default=str)})")
