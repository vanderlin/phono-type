import AppKit
import MLX
import ServiceManagement
import UserNotifications

/// One dictation, from key down to paste.
final class Session {
    var command: Bool
    var locked: Bool
    let app: String?, bundle: String?, pid: pid_t?
    var selection: String?
    let selectionDone = DispatchGroup()
    var stopped = false
    init(command: Bool, locked: Bool) {
        self.command = command
        self.locked = locked
        (app, bundle, pid) = SystemGlue.frontmostApp()
    }
    init(copying s: Session, app: String?, bundle: String?, pid: pid_t?) {
        command = s.command; locked = s.locked; selection = s.selection
        self.app = app; self.bundle = bundle; self.pid = pid
    }
}

/// The menu bar app: session flow, the worker, and the dashboard API (sayo/app.py).
final class AppState: NSObject, NSMenuDelegate {
    static var shared: AppState?

    let store: Store
    var cfg: [String: Any]
    let recorder = Recorder()
    let engine = Engine()
    let downloads = Downloads()
    var dashboard: Dashboard!
    var overlay: Overlay?
    var hotkey: Hotkey?
    var session: Session?
    var status: [String: Any] = ["text": "Starting…", "level": "busy"]
    var loading = false
    var pendingSwitch: [String: String] = [:]   // kind -> model to switch to once downloaded
    var switchFrom: [String: String] = [:]      // setting -> model we switched away from
    var failed: (Session, [Float])?
    let background: Bool
    private let captureQ = DispatchQueue(label: "phono.capture")
    private var jobs: AsyncStream<Job>.Continuation!
    private var statusItem: NSStatusItem!
    private var statusMenuItem: NSMenuItem!
    private var cleanupItem: NSMenuItem!
    private var recentMenu = NSMenu()
    private var permTimer: Timer?
    private var adopted = false

    enum Job { case load, process(Session, [Float]), delete(String), cleanupModels, unload }

    static let unsafeBareKeys: Set<Int> = Set(0 ..< 51).union([36, 48, 49, 51, 53])

    init(background: Bool) throws {
        self.background = background
        store = try Store()
        cfg = store.settings()
        super.init()
        AppState.shared = self
        recorder.deviceName = cfg["input_device"] as? String
        dashboard = Dashboard { [unowned self] m, a in try self.api(m, a) }
        downloads.onProgress = { [weak self] repo, done, total in DispatchQueue.main.async { self?.dlProgress(repo, done, total) } }
        downloads.onFinished = { [weak self] repo, err in DispatchQueue.main.async { self?.afterDownload(repo, err) } }
        let (stream, cont) = AsyncStream<Job>.makeStream()
        jobs = cont
        Task.detached { [weak self] in
            for await job in stream { await self?.handle(job) }
        }
    }

    // MARK: config
    static func engineConfig(_ store: Store) -> EngineConfig {
        let s = store.settings()
        return EngineConfig(
            whisperModel: s["whisper_model"] as? String ?? "mlx-community/whisper-large-v3-turbo",
            llmModel: s["llm_model"] as? String ?? "mlx-community/Qwen3.5-4B-MLX-4bit",
            language: s["language"] as? String,
            aiCleanup: truthy(s["ai_cleanup"]),
            dictionary: store.wordList(),
            replacements: store.replacements().compactMap { r in (r["heard"] as? String).flatMap { h in (r["wanted"] as? String).map { (h, $0) } } },
            snippets: store.snippets().compactMap { r in (r["trigger"] as? String).flatMap { t in (r["expansion"] as? String).map { (t, $0) } } },
            stylePrompts: s["style_prompts"] as? [String: String] ?? [:],
            styles: s["styles"] as? [String: [String]] ?? [:],
            openaiModel: s["openai_model"] as? String ?? "gpt-5-mini")
    }

    var shortcuts: [String: Binding] {
        var out: [String: Binding] = [:]
        for (k, v) in cfg["shortcuts"] as? [String: Any] ?? [:] { if let b = Binding(v) { out[k] = b } }
        return out
    }

    func refreshCfg() {
        cfg = store.settings()
        if let h = hotkey {
            h.shortcuts = shortcuts
            h.minHold = asDouble(cfg["min_hold_seconds"]) ?? 0.25
            h.doubleTap = asDouble(cfg["double_tap_seconds"]) ?? 0.35
        }
        cleanupItem?.state = truthy(cfg["ai_cleanup"]) ? .on : .off
    }

    // MARK: boot
    func boot() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.image = Brand.menubarImage()
        let menu = NSMenu()
        menu.delegate = self
        menu.addItem(withTitle: "Open \(Config.appName)", action: #selector(openDashboard), keyEquivalent: ",").target = self
        statusMenuItem = menu.addItem(withTitle: "Starting…", action: nil, keyEquivalent: "")
        statusMenuItem.target = self
        menu.addItem(.separator())
        cleanupItem = menu.addItem(withTitle: "AI Cleanup", action: #selector(toggleCleanup), keyEquivalent: "")
        cleanupItem.target = self
        cleanupItem.state = truthy(cfg["ai_cleanup"]) ? .on : .off
        let recent = menu.addItem(withTitle: "Recent", action: nil, keyEquivalent: "")
        recent.submenu = recentMenu
        menu.addItem(withTitle: "Retry Last Dictation", action: #selector(retryFailed), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit \(Config.appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        statusItem.menu = menu
        rebuildRecent()

        overlay = Overlay(levels: { [weak self] in self?.recorder.levelsSnapshot() ?? [] },
                          showIdle: truthy(cfg["show_idle_pill"]), position: cfg["pill_position"],
                          onClick: { [weak self] in self?.pillClicked() })
        overlay?.onMove = { [weak self] p in
            self?.store.setSetting("pill_position", p ?? NSNull())
            self?.cfg["pill_position"] = p ?? NSNull()
        }
        if !Config.testing { UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { _, _ in } }
        installHotkey(prompt: !Config.testing)
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in self?.checkIdle() }
        jobs.yield(.load)
        let firstRun = (asInt(store.stats()["dictations"]) ?? 0) < 3
        if !background || firstRun { openDashboard() }
    }

    func installHotkey(prompt: Bool) {
        let ok = Config.mas ? SystemGlue.listenAccess(prompt: prompt) : SystemGlue.accessibilityTrusted(prompt: prompt)
        guard ok else {
            setStatus(Config.mas ? "Needs Input Monitoring permission" : "Needs Accessibility permission", "err",
                      fix: Config.mas ? "input_monitoring" : "accessibility")
            if permTimer == nil {
                permTimer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.installHotkey(prompt: false) }
            }
            return
        }
        permTimer?.invalidate(); permTimer = nil
        if Config.mas && truthy(cfg["auto_paste"]) { _ = SystemGlue.postAccess(prompt: true) }
        let h = Hotkey(listenOnly: Config.mas)
        h.shortcuts = shortcuts
        h.minHold = asDouble(cfg["min_hold_seconds"]) ?? 0.25
        h.doubleTap = asDouble(cfg["double_tap_seconds"]) ?? 0.35
        h.onStart = { [weak self] c, l in self?.onStart(command: c, locked: l) }
        h.onStop = { [weak self] in self?.onStop() }
        h.onCancel = { [weak self] q in self?.onCancel(quiet: q) }
        h.onLock = { [weak self] in self?.onLock() }
        h.onCommand = { [weak self] in self?.onCommand() }
        guard h.install() else {
            setStatus("Can't read the keyboard — check Input Monitoring", "err", fix: "input_monitoring")
            return
        }
        hotkey = h
        if engine.ready { setReady() }
    }

    func shortcutLabels() -> [String: Any] {
        var out: [String: Any] = [:]
        for (k, b) in shortcuts { out[k] = ["label": Hotkey.label(b)] }
        return out
    }

    func setStatus(_ text: String, _ level: String = "busy", fix: String? = nil) {
        if status["text"] as? String != text { log(text) }
        status = ["text": text, "level": level, "fix": fix ?? NSNull()]
        statusMenuItem?.title = fix != nil ? "\(text) — Click to Fix" : text
        statusMenuItem?.action = fix != nil ? #selector(fixClicked) : nil
        dashboard?.emit("status", status.merging(["shortcuts": shortcutLabels()]) { a, _ in a })
    }

    func setReady() { setStatus("Ready — hold \(Hotkey.label(shortcuts["dictate"]))", "ok") }

    @objc func openDashboard() { dashboard.show() }
    @objc func fixClicked() { fix(status["fix"] as? String) }
    @objc func toggleCleanup() { _ = try? api("set_setting", ["key": "ai_cleanup", "value": !truthy(cfg["ai_cleanup"])]) }

    // MARK: key handlers (main thread)
    func onStart(command: Bool, locked: Bool) {
        let s = Session(command: command, locked: locked)
        session = s
        sound("Tink")
        engine.lastUsed = Date()
        if !engine.ready && !loading { jobs.yield(.load) }
        overlay?.setState(command ? "command" : (locked ? "locked" : "listening"))
        s.selectionDone.enter()
        captureQ.async { [weak self] in self?.beginCapture(s) }
    }

    private func beginCapture(_ s: Session) {
        if s.stopped { s.selectionDone.leave(); return }
        do {
            try recorder.start()
        } catch {
            log("mic error: \(error)")
            s.selectionDone.leave()
            DispatchQueue.main.async { self.flashError("Microphone unavailable", s) }
            return
        }
        if s.command { s.selection = SystemGlue.selectedText() }
        s.selectionDone.leave()
    }

    private func stopCapture(_ s: Session?) -> [Float] {
        captureQ.sync {
            s?.stopped = true
            return recorder.stop()
        }
    }

    func pillClicked() {
        if let h = hotkey { h.click() } else if session == nil { onStart(command: false, locked: true) } else if session?.locked == true { onStop() }
    }

    func onLock() {
        guard let s = session else { return }
        s.locked = true
        if !s.command { overlay?.setState("locked") }
    }

    func onCommand() {
        guard let s = session, !s.command else { return }
        s.command = true
        overlay?.setState("command")
        s.selectionDone.enter()
        DispatchQueue.global().async {
            s.selection = SystemGlue.selectedText()
            s.selectionDone.leave()
        }
    }

    func onStop() {
        let s = session
        session = nil
        s?.stopped = true
        sound("Pop")
        overlay?.setState("processing")
        DispatchQueue.global().async { [self] in
            let audio = stopCapture(s)
            if let s { jobs.yield(.process(s, audio)) }
        }
    }

    func onCancel(quiet: Bool) {
        let s = session
        session = nil
        s?.stopped = true
        if !quiet { sound("Funk") }
        overlay?.setState("idle")
        DispatchQueue.global().async { [self] in _ = stopCapture(s) }
    }

    // MARK: worker
    private func onMain(_ f: @escaping () -> Void) { DispatchQueue.main.async(execute: f) }

    private func mainCfg() -> EngineConfig { AppState.engineConfig(store) }  // Store is thread-safe

    private func handle(_ job: Job) async {
        do {
            switch job {
            case .load: await loadJob()
            case .delete(let id):
                let inUse = DispatchQueue.main.sync { [cfg["whisper_model"] as? String, cfg["llm_model"] as? String] }
                if !inUse.contains(id), !downloads.isActive(id) {
                    let freed = Models.delete(id, sweepBlobs: downloads.snapshot().isEmpty)
                    log("deleted \(id) (\(String(format: "%.1f", Double(freed) / 1e9)) GB)")
                    onMain { self.dashboard.emit("models_changed", [:]) }
                }
            case .cleanupModels:
                let inUse = DispatchQueue.main.sync { [cfg["whisper_model"] as? String, cfg["llm_model"] as? String] }
                var freed = 0
                for m in Models.catalog where Models.downloadable(m.id) && !inUse.contains(m.id) && !downloads.isActive(m.id)
                    && Models.diskSize(m.id) > 0 {
                    freed += Models.delete(m.id, sweepBlobs: false)
                }
                if downloads.snapshot().isEmpty { freed += Models.sweep() }
                log("cleanup freed \(String(format: "%.1f", Double(freed) / 1e9)) GB")
                onMain { self.dashboard.emit("models_changed", ["freed": freed]) }
            case .unload:
                let idle = DispatchQueue.main.sync { session == nil }
                if engine.ready && idle {
                    engine.unload()
                    log("models unloaded to free memory")
                    onMain { self.setReady(); self.dashboard.emit("models_changed", [:]) }
                }
            case .process(let s, let audio):
                if !engine.ready { await loadJob() }
                if engine.ready {
                    try await process(s, audio)
                    engine.lastUsed = Date()
                } else {
                    keepFailed(s, audio)
                    let msg = notReadyMessage()
                    onMain { self.flashError(msg, s) }
                }
            }
        } catch {
            log("job failed: \(error)")
            if case .process(let s, let audio) = job {
                keepFailed(s, audio)
                onMain { self.flashError("Dictation failed: \(error.localizedDescription) — Retry Last Dictation is in the menu", s) }
            } else {
                onMain { self.flashError("Error: \(error.localizedDescription)") }
            }
        }
    }

    private func loadJob() async {
        if engine.ready { return }
        if !adopted { adoptSharedCache(); adopted = true }
        let ec = mainCfg()
        loading = true
        defer { loading = false }
        do {
            let t0 = Date()
            try await engine.load(ec) { s in self.onMain { self.setStatus(s, "busy") } }
            log("models loaded in \(Int(Date().timeIntervalSince(t0) * 1000)) ms")
            onMain { self.loaded() }
            let autoDelete = DispatchQueue.main.sync { truthy(cfg["auto_delete_models"]) }
            for (key, old) in switchFrom {
                let new = key == "whisper_model" ? ec.whisperModel : ec.llmModel
                if autoDelete && old != new && Models.downloadable(old) && Models.downloadable(new) { jobs.yield(.delete(old)) }
            }
            switchFrom = [:]
        } catch let e as MissingModel {
            for r in e.repos { downloads.start(r) }
            onMain { self.setStatus("Downloading models…", "busy") }
        } catch {
            log("load failed: \(error)")
            engine.unload()
            if !switchFrom.isEmpty {
                let names = switchFrom.keys.map { k in Models.byID[k == "whisper_model" ? ec.whisperModel : ec.llmModel]?.name ?? "model" }
                    .joined(separator: ", ")
                let back = switchFrom
                switchFrom = [:]
                onMain {
                    for (k, old) in back { self.store.setSetting(k, old) }
                    self.refreshCfg()
                    self.setStatus("Couldn't use \(names): \(String(error.localizedDescription.prefix(80))). Switched back.", "err")
                    self.dashboard.emit("models_changed", [:])
                }
                jobs.yield(.load)
            } else {
                onMain { self.setStatus("Couldn't load models: \(String(error.localizedDescription.prefix(100)))", "err") }
            }
        }
    }

    /// Model folders the Python app left in the shared Hugging Face cache move into the
    /// app's folder (same as models.adopt_shared_cache, minus re-linking blobs).
    private func adoptSharedCache() {
        let fm = FileManager.default
        let shared = Config.home.appendingPathComponent(".cache/huggingface/hub")
        try? fm.createDirectory(at: Config.modelsDir, withIntermediateDirectories: true)
        for m in Models.catalog where Models.downloadable(m.id) {
            let src = Models.repoDir(m.id, root: shared), dst = Models.repoDir(m.id)
            if fm.fileExists(atPath: src.path) && !fm.fileExists(atPath: dst.path) {
                do { try fm.moveItem(at: src, to: dst); log("moved \(m.id) into \(Config.modelsDir.path)") } catch { log("could not move \(m.id): \(error)") }
            }
        }
    }

    private func keepFailed(_ s: Session, _ audio: [Float]) { if !audio.isEmpty { failed = (s, audio) } }

    private func notReadyMessage() -> String {
        let active = downloads.snapshot()
        if !active.isEmpty {
            let done = active.values.reduce(0) { $0 + $1.done }, total = max(active.values.reduce(0) { $0 + $1.total }, 1)
            return "Still downloading models (\(100 * done / total)%). Your dictation is saved: use Retry Last Dictation."
        }
        return "Models aren't loaded. Your dictation is saved: use Retry Last Dictation."
    }

    @objc func retryFailed() {
        guard let (s, audio) = failed else { showNotice("Nothing to retry."); return }
        failed = nil
        let (n, b, p) = SystemGlue.frontmostApp()
        overlay?.setState("processing")
        jobs.yield(.process(Session(copying: s, app: n, bundle: b, pid: p), audio))
    }

    private func checkIdle() {
        let mins = asInt(cfg["unload_after_minutes"]) ?? 15
        if mins > 0 && engine.ready && !loading && session == nil && Date().timeIntervalSince(engine.lastUsed) > Double(mins * 60) {
            jobs.yield(.unload)
        }
    }

    private func loaded() {
        if hotkey != nil { setReady() } else { setStatus("Models ready — waiting for permissions", "err") }
    }

    private func process(_ s: Session, _ audio: [Float]) async throws {
        if audio.count > 8000 && !audio.contains(where: { $0 != 0 }) {
            onMain { self.flashError("Mic is silent — allow Microphone access for \(Config.appName)", s) }
            return
        }
        let saveMode = DispatchQueue.main.sync { cfg["save_recordings"] as? String ?? "last100" }
        let saved = saveMode == "off" ? nil : AudioUtil.saveRecording(audio, keep: saveMode == "all" ? nil : 100)
        if AudioUtil.isSilent(audio) { log("silent, skipped: \(saved?.lastPathComponent ?? "-")"); onMain { self.backToIdle() }; return }
        let ec = mainCfg()
        let audioS = Double(audio.count) / 16000
        _ = s.selectionDone.wait(timeout: .now() + 1.5)
        let t0 = Date()
        let raw = try await engine.transcribe(AudioUtil.normalize(audio), ec)
        let t1 = Date()
        if let saved { log(String(format: "recording %@ (%.1fs)", saved.lastPathComponent, Double(audio.count) / 16000)) }
        if raw.isEmpty { onMain { self.backToIdle() }; return }
        var style: String? = nil
        var text: String
        let mode: String
        if s.command {
            do {
                text = try await engine.command(raw, selection: s.selection, app: s.app, ec)
            } catch {
                log("command failed: \(error)")
                store.addDictation(appName: s.app, bundleID: s.bundle, mode: "command", style: nil, raw: raw, text: raw,
                                   audioS: audioS, whisperMs: Int(t1.timeIntervalSince(t0) * 1000), llmMs: 0)
                onMain { self.rebuildRecent(); self.flashError("Command failed: \(String(error.localizedDescription.prefix(80))). Your words are in History.", s) }
                return
            }
            mode = "command"
        } else {
            let snip = TextRules.applySnippets(raw, ec.snippets)
            if snip != raw && ec.snippets.contains(where: { $0.1 == snip }) {
                text = snip
                store.snippetUsed(snip)
            } else {
                let st = Config.styleFor(ec.styles, bundleID: s.bundle)
                style = st
                text = TextRules.applySnippets(await engine.cleanup(raw, style: st, app: s.app, ec), ec.snippets)
                if let err = engine.lastError {
                    engine.lastError = nil
                    onMain { self.setStatus("Cleanup failed, used basic tidy: \(String(err.prefix(90)))", "err") }
                }
            }
            mode = "dictation"
            let trailing = DispatchQueue.main.sync { truthy(cfg["add_trailing_space"]) }
            if trailing, let last = text.last, ".!?,:;".contains(last) { text += " " }
        }
        let t2 = Date()
        log(String(format: "%.1fs audio | whisper %.0f ms | llm %.0f ms | %@ -> %@", audioS, t1.timeIntervalSince(t0) * 1000,
                   t2.timeIntervalSince(t1) * 1000, raw.debugDescription, text.debugDescription))
        if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let (restore, autoPaste) = DispatchQueue.main.sync { (truthy(cfg["restore_clipboard"]), cfg["auto_paste"] == nil || truthy(cfg["auto_paste"])) }
            if let pid = s.pid, SystemGlue.frontmostApp().pid != pid {
                // You switched apps while it was working: don't type into the wrong one.
                SystemGlue.copy(text)
                showNoticeAsync("Copied to the clipboard: you switched away from \(s.app ?? "the app").")
            } else if !SystemGlue.paste(text, restore: restore, autoPaste: autoPaste) {
                showNoticeAsync("Copied — press ⌘V to paste")
            }
            let row = store.addDictation(appName: s.app, bundleID: s.bundle, mode: mode, style: style, raw: raw,
                                         text: text.trimmingCharacters(in: .whitespacesAndNewlines), audioS: audioS,
                                         whisperMs: Int(t1.timeIntervalSince(t0) * 1000), llmMs: Int(t2.timeIntervalSince(t1) * 1000))
            onMain { self.rebuildRecent(); self.dashboard.emit("dictation", row) }
        }
        onMain { self.backToIdle() }
    }

    // MARK: UI
    func backToIdle() { if hotkey == nil || hotkey?.state == .idle { overlay?.setState("idle") } }

    /// Show an error. s is the dictation it belongs to: an error from an earlier dictation
    /// must not cut off one that is recording now.
    func flashError(_ message: String, _ s: Session? = nil) {
        sound("Basso")
        showNotice(message)
        if let cur = session, cur !== s { return }
        if session != nil { onCancel(quiet: true) }
        hotkey?.reset()
        session = nil
        overlay?.setState("error")
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { self.backToIdle() }
    }

    func showNotice(_ message: String) {
        log("notice: \(message)")
        if Config.testing { return }
        let c = UNMutableNotificationContent()
        c.title = Config.appName
        c.body = message
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil))
    }

    private func showNoticeAsync(_ m: String) { onMain { self.showNotice(m) } }

    private func sound(_ name: String) { if truthy(cfg["sounds"]) { SystemGlue.play(name) } }

    func rebuildRecent() {
        recentMenu.removeAllItems()
        let rows = store.history(limit: 8)
        if rows.isEmpty { recentMenu.addItem(withTitle: "Nothing yet", action: nil, keyEquivalent: ""); return }
        for r in rows {
            let full = r["text"] as? String ?? ""
            let t = full.replacingOccurrences(of: "\n", with: " ")
            let item = recentMenu.addItem(withTitle: t.count <= 56 ? t : String(t.prefix(53)) + "…", action: #selector(copyRecent(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = full
        }
    }

    @objc func copyRecent(_ item: NSMenuItem) { if let t = item.representedObject as? String { SystemGlue.copy(t) } }

    // MARK: model files
    private func dlProgress(_ repo: String, _ done: Int, _ total: Int) {
        dashboard.emit("model_progress", ["id": repo, "done": done, "total": total])
        if !engine.ready {
            let pct = total > 0 ? 100 * done / total : 0
            setStatus("Downloading \(Models.byID[repo]?.name ?? repo)… \(pct)%", "busy")
        }
    }

    private func afterDownload(_ repo: String, _ error: String?) {
        if let error {
            setStatus("Download failed: \(Models.byID[repo]?.name ?? repo) — pick it again in Settings to retry", "err")
            log("download \(repo) failed: \(error)")
            pendingSwitch = pendingSwitch.filter { $0.value != repo }
        } else {
            let kind = Models.byID[repo]?.kind
            if let kind, pendingSwitch[kind] == repo {
                pendingSwitch[kind] = nil
                switchModel(repo)
            } else if !engine.ready && downloads.snapshot().isEmpty {
                jobs.yield(.load)
            }
        }
        dashboard.emit("models_changed", [:])
    }

    func yieldJob(_ j: Job) { jobs.yield(j) }
    func yieldLoad() { jobs.yield(.load) }
    func useModel(_ id: String) { switchModel(id) }

    private func switchModel(_ repo: String) {
        guard let m = Models.byID[repo] else { return }
        let key = m.kind == "speech" ? "whisper_model" : "llm_model"
        let old = cfg[key] as? String
        if old == repo { return }
        if switchFrom[key] == nil, let old { switchFrom[key] = old }
        store.setSetting(key, repo)
        refreshCfg()
        engine.markStale()
        jobs.yield(.load)
        dashboard.emit("models_changed", [:])
    }

    // MARK: permissions
    func fix(_ which: String?) {
        let f = which ?? "accessibility"
        let pane: String
        if f == "accessibility" {
            _ = SystemGlue.accessibilityTrusted(prompt: true)
            pane = "Privacy_Accessibility"
        } else {
            if Config.mas { _ = SystemGlue.listenAccess(prompt: true) }
            pane = "Privacy_ListenEvent"
        }
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")!)
    }

    // MARK: launch at login
    static var loginAgent: URL { Config.home.appendingPathComponent("Library/LaunchAgents/\(Config.bundleID).login.plist") }

    static func launchAtLoginEnabled() -> Bool {
        if Config.mas { return SMAppService.mainApp.status == .enabled }
        return FileManager.default.fileExists(atPath: loginAgent.path)
    }

    /// A per-user LaunchAgent that opens the app quietly at login (same file as the Python app).
    static func setLaunchAtLogin(_ on: Bool) {
        if Config.mas {
            do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } } catch { log("login item: \(error)") }
            return
        }
        if !on { try? FileManager.default.removeItem(at: loginAgent); return }
        let plist: [String: Any] = ["Label": "\(Config.bundleID).login",
                                    "ProgramArguments": ["/usr/bin/open", "-g", "-a", Bundle.main.bundlePath, "--args", "--background"],
                                    "RunAtLoad": true]
        try? FileManager.default.createDirectory(at: loginAgent.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let d = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) { try? d.write(to: loginAgent) }
    }
}
