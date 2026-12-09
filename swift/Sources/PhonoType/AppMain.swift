import AppKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    var state: AppState?
    let background: Bool
    init(background: Bool) { self.background = background }

    func applicationDidFinishLaunching(_ n: Notification) {
        do {
            state = try AppState(background: background)
            state?.boot()
        } catch {
            log("startup failed: \(error)")
            let a = NSAlert()
            a.messageText = "\(Config.appName) couldn't start"
            a.informativeText = error.localizedDescription
            a.runModal()
            NSApp.terminate(nil)
        }
    }

    /// Clicking the app in the Dock, Finder or Spotlight while it runs opens the dashboard.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        state?.openDashboard()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

enum AppMain {
    static var delegate: AppDelegate?
    static var lockFD: Int32 = -1

    static func run() {
        redirectLogs()
        let testing = Config.env["PHONO_APP_DIR"] != nil
        if !testing { Config.migrateFromSayo() }
        singleInstanceOrExit()
        if !testing && !Config.mas && FileManager.default.fileExists(atPath: AppState.loginAgent.path) {
            AppState.setLaunchAtLogin(true)  // rewrite: it may point at the Python build
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let d = AppDelegate(background: CommandLine.arguments.contains("--background"))
        delegate = d
        app.delegate = d
        app.run()
    }

    static func redirectLogs() {
        try? FileManager.default.createDirectory(at: Config.logDir, withIntermediateDirectories: true)
        if isatty(STDOUT_FILENO) == 0 {
            freopen(Config.logPath.path, "a", stdout)
            freopen(Config.logPath.path, "a", stderr)
            setvbuf(stdout, nil, _IOLBF, 0)
        }
        log("Phono Type (Swift) starting, pid \(getpid())")
    }

    /// Only one copy may run (the Python and Swift builds share this lock).
    static func singleInstanceOrExit() {
        try? FileManager.default.createDirectory(at: Config.appDir, withIntermediateDirectories: true)
        lockFD = open(Config.appDir.appendingPathComponent("app.lock").path, O_CREAT | O_RDWR, 0o644)
        if flock(lockFD, LOCK_EX | LOCK_NB) != 0 {
            log("already running; exiting")
            exit(0)
        }
        ftruncate(lockFD, 0)
        let pid = "\(getpid())"
        _ = pid.withCString { write(lockFD, $0, strlen($0)) }
    }

    /// Needed for ⌘C/⌘V/⌘A in text fields and ⌘W/⌘Q while the window is open.
    static func installMainMenu() {
        let bar = NSMenu()
        func sub(_ title: String, _ items: [(String, Selector, String)?]) {
            let top = NSMenuItem()
            let m = NSMenu(title: title)
            for i in items {
                guard let (t, sel, key) = i else { m.addItem(.separator()); continue }
                m.addItem(withTitle: t, action: sel, keyEquivalent: key)
            }
            top.submenu = m
            bar.addItem(top)
        }
        let n = Config.appName
        sub(n, [("Hide \(n)", #selector(NSApplication.hide(_:)), "h"), nil, ("Quit \(n)", #selector(NSApplication.terminate(_:)), "q")])
        sub("Edit", [("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"), nil,
                     ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
                     ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        sub("Window", [("Close", #selector(NSWindow.performClose(_:)), "w"), ("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")])
        NSApp.mainMenu = bar
    }
}
