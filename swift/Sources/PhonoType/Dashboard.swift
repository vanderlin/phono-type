import AppKit
import WebKit

/// The dashboard window: the existing web UI (sayo/ui/index.html) in a WKWebView, with the
/// same bridge as sayo/dashboard.py.
///   JS -> Swift: window.webkit.messageHandlers.api.postMessage(JSON {id, method, args})
///   Swift -> JS: window.__reply(id, result, error) and window.__event(name, payload)
final class Dashboard: NSObject, WKScriptMessageHandler, NSWindowDelegate {
    typealias Handler = (_ method: String, _ args: [String: Any]) throws -> Any?
    let handler: Handler
    private var window: NSWindow?
    private var webview: WKWebView?
    private var ready = false

    init(handler: @escaping Handler) { self.handler = handler }

    var visible: Bool { window?.isVisible ?? false }

    private final class DragStrip: NSView {
        override func mouseDown(with event: NSEvent) {
            if event.clickCount == 2 { window?.performZoom(nil) } else { window?.performDrag(with: event) }
        }
    }

    private final class WeakHandler: NSObject, WKScriptMessageHandler {
        weak var target: Dashboard?
        init(_ t: Dashboard) { target = t }
        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
            target?.userContentController(c, didReceive: m)
        }
    }

    private func build() {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1040, height: 700),
                         styleMask: [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = Config.appName
        w.titlebarAppearsTransparent = true
        w.titleVisibility = .hidden
        w.minSize = NSSize(width: 820, height: 560)
        w.isReleasedWhenClosed = false
        w.center()
        w.setFrameAutosaveName("SayoDashboard")
        w.backgroundColor = .windowBackgroundColor
        w.delegate = self

        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(WeakHandler(self), name: "api")
        // Page errors go to the app log.
        let hook = """
        (function(){ const post = m => window.webkit.messageHandlers.api.postMessage(JSON.stringify({id: null, method: '__log', args: {m: String(m)}}));
          window.addEventListener('error', e => post('error: ' + e.message + ' @' + e.lineno));
          window.addEventListener('unhandledrejection', e => post('rejection: ' + (e.reason && e.reason.message || e.reason)));
          const ce = console.error; console.error = (...a) => { post('console: ' + a.join(' ')); ce(...a); }; })();
        """
        cfg.userContentController.addUserScript(WKUserScript(source: hook, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let content = w.contentView!
        let wv = WKWebView(frame: content.bounds, configuration: cfg)
        wv.autoresizingMask = [.width, .height]
        wv.setValue(false, forKey: "drawsBackground")
        content.addSubview(wv)
        let strip = DragStrip(frame: NSRect(x: 0, y: content.bounds.height - 28, width: content.bounds.width, height: 28))
        strip.autoresizingMask = [.width, .minYMargin]
        content.addSubview(strip)
        let index = Config.resource("index.html")
        wv.loadFileURL(index, allowingReadAccessTo: index.deletingLastPathComponent())
        window = w
        webview = wv
    }

    func show() {
        NSApp.setActivationPolicy(.regular)
        AppMain.installMainMenu()
        if window == nil { build() } else if ready { emit("refresh", [:]) }
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) { NSApp.setActivationPolicy(.accessory) }

    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? String, let msg = JSON.decode(body) as? [String: Any] else { return }
        let id = msg["id"], method = msg["method"] as? String ?? "", args = msg["args"] as? [String: Any] ?? [:]
        if method == "__log" { log("dashboard \((args["m"] as? String) ?? "")"); return }
        if method == "ready" {
            ready = true
            if let dir = Config.env["PHONO_SNAPSHOTS"] { snapshotPages(to: dir) }
        }
        do {
            reply(id, try handler(method, args) ?? NSNull(), nil)
        } catch {
            log("api \(method) failed: \(error.localizedDescription)")
            reply(id, NSNull(), error.localizedDescription)
        }
    }

    /// Test hook: render every page to PNG (PHONO_SNAPSHOTS=<dir>).
    private func snapshotPages(to dir: String) {
        let pages = ["home", "history", "dictionary", "snippets", "style", "settings"]
        func step(_ i: Int) {
            guard i < pages.count else { log("snapshots done"); return }
            emit("navigate", ["page": pages[i]])
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                self.webview?.takeSnapshot(with: nil) { img, _ in
                    if let img, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) {
                        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "\(dir)/\(pages[i]).png"))
                    }
                    step(i + 1)
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { step(0) }
    }

    private func js(_ code: String) { webview?.evaluateJavaScript(code, completionHandler: nil) }

    private func reply(_ id: Any?, _ result: Any, _ error: String?) {
        js("window.__reply(\(JSON.encode(id ?? NSNull())), \(JSON.encode(result)), \(JSON.encode(error ?? NSNull())))")
    }

    /// Push an event to the page (no-op when the window isn't open).
    func emit(_ name: String, _ payload: Any) {
        guard ready, visible else { return }
        js("window.__event(\(JSON.encode(name)), \(JSON.encode(payload)))")
    }
}

struct APIError: LocalizedError { let message: String; var errorDescription: String? { message } }
