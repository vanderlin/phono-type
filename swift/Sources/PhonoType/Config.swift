import Foundation

/// App identity, paths and default settings (sayo/config.py). Settings live in the database.
enum Config {
    static let appName = "Phono Type"
    static let oldName = "Sayo"
    static var bundleID: String { Bundle.main.bundleIdentifier ?? "local.sayo.dictation" }
    /// The App Store build is sandboxed: no Accessibility API, listen-only hotkey tap.
    static let mas: Bool = ProcessInfo.processInfo.environment["APP_SANDBOX_CONTAINER_ID"] != nil

    static let home = FileManager.default.homeDirectoryForCurrentUser
    static let env = ProcessInfo.processInfo.environment
    /// Test runs against a copy of the data: no system prompts, no migration.
    static let testing = env["PHONO_APP_DIR"] != nil
    /// PHONO_APP_DIR points the app at another data folder (tests against a copy of the DB).
    static let appDir = env["PHONO_APP_DIR"].map { URL(fileURLWithPath: $0) }
        ?? home.appendingPathComponent("Library/Application Support/\(appName)")
    static let logDir = env["PHONO_APP_DIR"].map { URL(fileURLWithPath: $0) }
        ?? home.appendingPathComponent("Library/Logs/\(appName)")
    static let modelsDir = env["PHONO_MODELS_DIR"].map { URL(fileURLWithPath: $0) }
        ?? home.appendingPathComponent("Library/Application Support/\(appName)/models")
    static let dbPath = appDir.appendingPathComponent("sayo.db")
    static let oldAppDir = home.appendingPathComponent("Library/Application Support/\(oldName)")
    static let logPath = logDir.appendingPathComponent("sayo.log")

    // CGEventFlags bits used by shortcuts.
    static let SHIFT = 0x20000, CTRL = 0x40000, OPT = 0x80000, CMD = 0x100000, FN = 0x800000

    /// Defaults, as JSON values, exactly as sayo/config.py DEFAULTS.
    static let defaults: [String: Any] = [
        "shortcuts": [
            "dictate": ["type": "modifier", "key": 63, "mods": 0],
            "command": ["type": "modifier", "key": 63, "mods": CTRL],
            "hands_free": NSNull(),
        ] as [String: Any],
        "whisper_model": "mlx-community/whisper-large-v3-turbo",
        "llm_model": "mlx-community/Qwen3.5-4B-MLX-4bit",
        "language": NSNull(),
        "ai_cleanup": true,
        "sounds": true,
        "show_idle_pill": true,
        "pill_position": NSNull(),
        "add_trailing_space": true,
        "restore_clipboard": true,
        "auto_paste": true,
        "min_hold_seconds": 0.25,
        "double_tap_seconds": 0.35,
        "input_device": NSNull(),
        "unload_after_minutes": 5,
        "auto_delete_models": true,
        "save_recordings": "last100",   // off | last100 | all
        "openai_model": "gpt-5-mini",
        "typing_wpm": 40,
        "styles": [
            "casual": ["com.tinyspeck.slackmacgap", "com.apple.MobileSMS", "com.hnc.Discord",
                       "net.whatsapp.WhatsApp", "ru.keepcoder.Telegram", "com.facebook.archon"],
            "formal": ["com.apple.mail", "com.microsoft.Outlook", "com.superhuman.electron",
                       "com.microsoft.Word", "com.apple.iWork.Pages"],
            "code": ["com.microsoft.VSCode", "com.todesktop.230313mzl4w4u92", "dev.zed.Zed",
                     "com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable",
                     "com.mitchellh.ghostty", "com.apple.dt.Xcode", "com.jetbrains.*",
                     "com.anthropic.claudefordesktop"],
        ],
        "style_prompts": [
            "default": "Write clean, natural prose with correct punctuation.",
            "casual": "This is a chat message. Keep it conversational and light. Do not add a trailing period to a single short sentence.",
            "formal": "This is an email or document. Use complete sentences, proper capitalization and punctuation, and paragraph breaks where the topic shifts.",
            "code": "This is a developer tool. Preserve technical terms, file names, code identifiers (snake_case, camelCase, dotted.paths), flags and CLI commands exactly. Do not add markdown.",
        ],
    ]

    static let oldExampleSnippet = ("my calendar link", "https://cal.example.com/me")

    static let languages: [[Any]] = [
        [NSNull(), "Auto-detect"], ["en", "English"], ["es", "Spanish"], ["fr", "French"],
        ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"], ["nl", "Dutch"],
        ["sv", "Swedish"], ["pl", "Polish"], ["uk", "Ukrainian"], ["ru", "Russian"],
        ["tr", "Turkish"], ["ar", "Arabic"], ["he", "Hebrew"], ["hi", "Hindi"],
        ["ja", "Japanese"], ["ko", "Korean"], ["zh", "Chinese"],
    ]
    static let unloadChoices: [[Any]] = [[0, "Never"], [5, "After 5 minutes"],
                                         [15, "After 15 minutes"], [60, "After 1 hour"]]

    static func styleFor(_ styles: [String: [String]], bundleID: String?) -> String {
        guard let b = bundleID else { return "default" }
        for (style, ids) in styles {
            for p in ids {
                if p.hasSuffix("*"), b.hasPrefix(String(p.dropLast())) { return style }
                if p == b { return style }
            }
        }
        return "default"
    }

    /// Where bundled resources live: the app's Resources, or PHONO_RESOURCES for CLI runs.
    static func resource(_ name: String) -> URL {
        if let r = ProcessInfo.processInfo.environment["PHONO_RESOURCES"] {
            return URL(fileURLWithPath: r).appendingPathComponent(name)
        }
        return Bundle.main.resourceURL!.appendingPathComponent(name)
    }

    /// One-time move of ~/Library/Application Support/Sayo into the Phono Type folder
    /// (same rules as config.migrate_from_sayo).
    static func migrateFromSayo() {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: oldAppDir.path, isDirectory: &isDir), isDir.boolValue,
              !fm.fileExists(atPath: dbPath.path) else { return }
        let lock = oldAppDir.appendingPathComponent("app.lock")
        if fm.fileExists(atPath: lock.path) {
            let fd = open(lock.path, O_RDWR)
            if fd >= 0 {
                defer { close(fd) }
                if flock(fd, LOCK_EX | LOCK_NB) != 0 { log("Sayo is still running; not moving its data yet"); return }
            }
        }
        do {
            if !fm.fileExists(atPath: appDir.path) {
                try fm.createDirectory(at: appDir.deletingLastPathComponent(), withIntermediateDirectories: true)
                try fm.moveItem(at: oldAppDir, to: appDir)
            } else {
                for name in try fm.contentsOfDirectory(atPath: oldAppDir.path) {
                    let src = oldAppDir.appendingPathComponent(name), dst = appDir.appendingPathComponent(name)
                    if let items = try? fm.contentsOfDirectory(atPath: dst.path), items.isEmpty {
                        try? fm.removeItem(at: dst)
                    }
                    if !fm.fileExists(atPath: dst.path) { try fm.moveItem(at: src, to: dst) }
                }
                if (try? fm.contentsOfDirectory(atPath: oldAppDir.path))?.isEmpty == true {
                    try fm.removeItem(at: oldAppDir)
                } else {
                    try fm.moveItem(at: oldAppDir, to: appDir.appendingPathComponent("from-sayo"))
                }
            }
            log("moved \(oldAppDir.path) to \(appDir.path)")
        } catch { log("migration failed: \(error)") }
    }
}

/// Log lines go to stdout, which the app points at ~/Library/Logs/Phono Type/sayo.log.
func log(_ s: String) {
    let ts = ISO8601DateFormatter.string(from: Date(), timeZone: .current,
                                         formatOptions: [.withTime, .withColonSeparatorInTime])
    print("[\(ts)] [phono] \(s)")
    fflush(stdout)
}

/// JSON helpers: settings are stored as JSON text, like json.dumps in Python.
enum JSON {
    static func encode(_ v: Any) -> String {
        if v is NSNull { return "null" }
        // An invalid value raises an Objective-C exception (a crash), so check first.
        guard JSONSerialization.isValidJSONObject([v]) else { log("JSON: can't encode \(type(of: v))"); return "null" }
        if let d = try? JSONSerialization.data(
            withJSONObject: v, options: [.fragmentsAllowed, .sortedKeys, .withoutEscapingSlashes]) {
            return String(data: d, encoding: .utf8)!
        }
        return "null"
    }

    static func decode(_ s: String) -> Any? {
        try? JSONSerialization.jsonObject(with: Data(s.utf8), options: [.fragmentsAllowed])
    }
}

/// Bools from JSON come back as NSNumber; these read settings the way Python's truthiness does.
func truthy(_ v: Any?) -> Bool {
    switch v {
    case nil, is NSNull: return false
    case let b as Bool: return b
    case let n as NSNumber: return n.doubleValue != 0
    case let s as String: return !s.isEmpty
    default: return true
    }
}

func asInt(_ v: Any?) -> Int? { (v as? NSNumber)?.intValue ?? (v as? Int) }
func asDouble(_ v: Any?) -> Double? { (v as? NSNumber)?.doubleValue ?? (v as? Double) }
func asString(_ v: Any?) -> String? { v as? String }
