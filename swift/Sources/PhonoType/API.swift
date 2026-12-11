import AppKit

/// The dashboard API: the api_* methods of sayo/app.py, called by sayo/ui/index.html.
extension AppState {
    func api(_ method: String, _ a: [String: Any]) throws -> Any? {
        func s(_ k: String) -> String { a[k] as? String ?? "" }
        switch method {
        case "ready": return true
        case "overview":
            return ["stats": store.stats(typingWPM: asDouble(cfg["typing_wpm"]) ?? 40),
                    "recent": store.history(limit: 5),
                    "status": status.merging(["shortcuts": shortcutLabels()]) { x, _ in x },
                    "typing_wpm": cfg["typing_wpm"] ?? 40]
        case "history": return store.history(query: s("query"), limit: 50, beforeID: asInt(a["before_id"]))
        case "delete_dictation": store.deleteDictation(asInt(a["id"]) ?? -1); rebuildRecent()
        case "clear_history": store.clearHistory(); rebuildRecent()
        case "copy": SystemGlue.copy(s("text"))

        case "dictionary": return ["words": store.words(), "replacements": store.replacements()]
        case "add_word": store.addWord(s("word")); refreshCfg()
        case "delete_word": store.deleteWord(s("word")); refreshCfg()
        case "set_replacement": store.setReplacement(s("heard"), s("wanted")); refreshCfg()
        case "delete_replacement": store.deleteReplacement(s("heard")); refreshCfg()
        case "snippets": return store.snippets()
        case "set_snippet": store.setSnippet(s("trigger"), s("expansion"), oldTrigger: a["old_trigger"] as? String); refreshCfg()
        case "delete_snippet": store.deleteSnippet(s("trigger")); refreshCfg()

        case "styles":
            let styles = cfg["styles"] as? [String: [String]] ?? [:]
            let apps = store.appsSeen().map { r -> [String: Any] in
                var r = r
                r["style"] = Config.styleFor(styles, bundleID: r["bundle_id"] as? String)
                return r
            }
            return ["prompts": cfg["style_prompts"] ?? [:], "apps": apps]
        case "set_style_prompt":
            var prompts = cfg["style_prompts"] as? [String: String] ?? [:]
            let t = s("text").trimmingCharacters(in: .whitespacesAndNewlines)
            prompts[s("style")] = t.isEmpty ? ((Config.defaults["style_prompts"] as? [String: String])?[s("style")] ?? "") : t
            store.setSetting("style_prompts", prompts)
            refreshCfg()
        case "set_app_style":
            let bundle = s("bundle_id"), style = s("style")
            var styles = (cfg["styles"] as? [String: [String]] ?? [:]).mapValues { $0.filter { $0 != bundle } }
            if style != "default" { styles[style, default: []].insert(bundle, at: 0) }
            store.setSetting("styles", styles)
            refreshCfg()

        case "settings":
            var values: [String: Any] = [:]
            for k in ["ai_cleanup", "sounds", "show_idle_pill", "add_trailing_space", "restore_clipboard", "input_device",
                      "language", "unload_after_minutes", "auto_delete_models", "openai_model", "auto_paste", "save_recordings"] {
                values[k] = cfg[k] ?? NSNull()
            }
            values["launch_at_login"] = AppState.launchAtLoginEnabled()
            var sc: [String: Any] = [:]
            for k in ["dictate", "command", "hands_free"] { sc[k] = shortcuts[k].map { ["label": Hotkey.label($0)] } ?? NSNull() }
            return ["values": values, "shortcuts": sc,
                    "mics": Array(Set(Recorder.inputDevices().map { $0.1 })).sorted(),
                    "languages": Config.languages, "unload_choices": Config.unloadChoices,
                    "accessibility": SystemGlue.accessibilityTrusted(prompt: false),
                    "db_path": Config.dbPath.path, "edition": Config.mas ? "mas" : "direct"]
        case "set_setting":
            let key = s("key"), value = a["value"] ?? NSNull()
            if key == "launch_at_login" { AppState.setLaunchAtLogin(truthy(value)); return nil }
            let old = cfg[key]
            store.setSetting(key, value)
            refreshCfg()
            switch key {
            case "show_idle_pill": overlay?.showIdle = truthy(value); backToIdle()
            case "input_device": recorder.deviceName = value as? String
            case "whisper_model", "llm_model":
                if (old as? String) != (value as? String) { engine.markStale(); yieldLoad() }
            default: break
            }

        case "models":
            let inUse = Set([cfg["whisper_model"] as? String, cfg["llm_model"] as? String].compactMap { $0 })
            let active = downloads.snapshot()
            var out: [[String: Any]] = []
            for m in Models.catalog {
                let size = Models.diskSize(m.id), local = Models.downloadable(m.id)
                var d = m.dict
                d["installed"] = local ? (size > 0 && Models.localPath(m.id) != nil) : true
                d["local"] = local
                d["needs_key"] = Models.cloudProviders.contains(m.provider) && Keys.get(m.provider) == nil
                    && !(m.provider == "claude" && ProcessInfo.processInfo.environment["ANTHROPIC_API_KEY"] != nil)
                d["disk_bytes"] = size
                d["in_use"] = inUse.contains(m.id)
                d["pending"] = pendingSwitch.values.contains(m.id)
                d["downloading"] = active[m.id].map { ["done": $0.done, "total": $0.total] } ?? NSNull()
                out.append(d)
            }
            let total = out.reduce(0) { $0 + (asInt($1["disk_bytes"]) ?? 0) }
            let unused = out.filter { !truthy($0["in_use"]) && $0["downloading"] is NSNull }.reduce(0) { $0 + (asInt($1["disk_bytes"]) ?? 0) }
            var keys: [String: Any] = [:]
            for p in Keys.providers.keys { keys[p] = Keys.masked(p) ?? NSNull() }
            return ["models": out, "total_bytes": total, "folder": Config.modelsDir.path, "loaded": engine.ready,
                    "unused_bytes": unused, "openai_model": cfg["openai_model"] ?? NSNull(), "keys": keys]
        case "set_key":
            guard Keys.providers[s("provider")] != nil else { throw APIError(message: "unknown provider") }
            Keys.set(s("provider"), s("key"))
            dashboard.emit("models_changed", [:])
        case "use_model":
            let id = s("id")
            guard let m = Models.byID[id] else { throw APIError(message: "unknown model") }
            if Models.ready(id) { useModel(id) } else { pendingSwitch[m.kind] = id; downloads.start(id) }
            dashboard.emit("models_changed", [:])
        case "delete_model":
            let id = s("id")
            guard Models.downloadable(id) else { throw APIError(message: "Nothing to delete: this engine has no files on disk.") }
            if [cfg["whisper_model"] as? String, cfg["llm_model"] as? String].contains(id) {
                throw APIError(message: "That model is in use. Switch to another one first.")
            }
            yieldJob(.delete(id))
        case "cleanup_models": yieldJob(.cleanupModels)
        case "free_memory": yieldJob(.unload)
        case "reveal_models":
            try? FileManager.default.createDirectory(at: Config.modelsDir, withIntermediateDirectories: true)
            NSWorkspace.shared.open(Config.modelsDir)

        case "record_shortcut":
            guard let h = hotkey else { return false }
            let name = s("name")
            h.startCapture { [weak self] b in self?.shortcutRecorded(name, b) }
            return true
        case "cancel_record": hotkey?.cancelCapture()
        case "clear_shortcut":
            let name = s("name")
            if name == "dictate" { return nil }
            var sc = cfg["shortcuts"] as? [String: Any] ?? [:]
            sc[name] = NSNull()
            store.setSetting("shortcuts", sc)
            refreshCfg()

        case "open_accessibility": fix("accessibility")
        case "fix": fix(a["fix"] as? String ?? status["fix"] as? String)
        case "reveal_recordings":
            try? FileManager.default.createDirectory(at: AudioUtil.recordingsDir, withIntermediateDirectories: true)
            NSWorkspace.shared.open(AudioUtil.recordingsDir)
        case "reveal_data": NSWorkspace.shared.activateFileViewerSelecting([Config.dbPath])
        case "open_logs":
            NSWorkspace.shared.open([Config.logPath], withApplicationAt: URL(fileURLWithPath: "/System/Applications/Utilities/Console.app"),
                                    configuration: NSWorkspace.OpenConfiguration())
        default:
            throw APIError(message: "unknown method \(method)")
        }
        return nil
    }

    private func shortcutRecorded(_ name: String, _ b: Binding?) {
        var error: Any = NSNull()
        if let b {
            let bare = b.type == "key" && b.mods & (Hotkey.ALL & ~Hotkey.FN) == 0
            if bare && AppState.unsafeBareKeys.contains(b.key) {
                error = "Pick a modifier (fn, ⌥, ⌘…), an F-key, or a key combined with modifiers."
            } else {
                var sc = cfg["shortcuts"] as? [String: Any] ?? [:]
                for (k, v) in sc where k != name && Binding(v) == b { sc[k] = NSNull() }  // one action per shortcut
                sc[name] = b.dict
                store.setSetting("shortcuts", sc)
                refreshCfg()
                if engine.ready { setReady() }
            }
        }
        dashboard.emit("shortcut_recorded", ["name": name, "error": error])
    }
}
