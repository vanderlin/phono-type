import Foundation
import SQLite3

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

/// The SQLite database, same schema and JSON settings as sayo/store.py, so history and
/// settings carry over between the Python and Swift apps.
final class Store {
    static let schema = """
    CREATE TABLE IF NOT EXISTS dictations (
        id          INTEGER PRIMARY KEY,
        ts          REAL NOT NULL,
        app_name    TEXT,
        bundle_id   TEXT,
        mode        TEXT NOT NULL DEFAULT 'dictation',   -- dictation | command
        style       TEXT,
        raw         TEXT NOT NULL,
        text        TEXT NOT NULL,
        words       INTEGER NOT NULL DEFAULT 0,
        audio_s     REAL NOT NULL DEFAULT 0,
        whisper_ms  INTEGER,
        llm_ms      INTEGER
    );
    CREATE INDEX IF NOT EXISTS dictations_ts ON dictations(ts);
    CREATE TABLE IF NOT EXISTS dictionary (
        word    TEXT PRIMARY KEY COLLATE NOCASE,
        created REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS replacements (
        heard   TEXT PRIMARY KEY COLLATE NOCASE,
        wanted  TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS snippets (
        trigger   TEXT PRIMARY KEY COLLATE NOCASE,
        expansion TEXT NOT NULL,
        uses      INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """

    typealias Row = [String: Any]
    private var db: OpaquePointer?
    private let lock = NSRecursiveLock()

    init(path: URL = Config.dbPath) throws {
        try FileManager.default.createDirectory(at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard sqlite3_open_v2(path.path, &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX, nil) == SQLITE_OK else {
            throw NSError(domain: "store", code: 1, userInfo: [NSLocalizedDescriptionKey: "Can't open \(path.path)"])
        }
        sqlite3_busy_timeout(db, 3000)
        exec("PRAGMA journal_mode=WAL")
        exec(Store.schema)
        let (t, e) = Config.oldExampleSnippet
        if snippets().contains(where: { ($0["trigger"] as? String) == t && ($0["expansion"] as? String) == e }) {
            deleteSnippet(t)
        }
    }

    deinit { sqlite3_close(db) }

    // MARK: helpers
    private func exec(_ sql: String) {
        lock.lock(); defer { lock.unlock() }
        var err: UnsafeMutablePointer<CChar>?
        if sqlite3_exec(db, sql, nil, nil, &err) != SQLITE_OK {
            log("sqlite: \(String(cString: err!))")
            sqlite3_free(err)
        }
    }

    private func bind(_ stmt: OpaquePointer?, _ args: [Any?]) {
        for (i, a) in args.enumerated() {
            let idx = Int32(i + 1)
            switch a {
            case nil, is NSNull: sqlite3_bind_null(stmt, idx)
            case let v as Int: sqlite3_bind_int64(stmt, idx, Int64(v))
            case let v as Int64: sqlite3_bind_int64(stmt, idx, v)
            case let v as Double: sqlite3_bind_double(stmt, idx, v)
            case let v as String: sqlite3_bind_text(stmt, idx, v, -1, SQLITE_TRANSIENT)
            case let v as NSNumber: sqlite3_bind_double(stmt, idx, v.doubleValue)
            default: sqlite3_bind_text(stmt, idx, "\(a!)", -1, SQLITE_TRANSIENT)
            }
        }
    }

    @discardableResult
    func query(_ sql: String, _ args: [Any?] = []) -> [Row] {
        lock.lock(); defer { lock.unlock() }
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            log("sqlite prepare: \(String(cString: sqlite3_errmsg(db))) in \(sql)")
            return []
        }
        defer { sqlite3_finalize(stmt) }
        bind(stmt, args)
        var rows: [Row] = []
        while true {
            let rc = sqlite3_step(stmt)
            if rc == SQLITE_DONE { break }
            if rc != SQLITE_ROW { log("sqlite step: \(String(cString: sqlite3_errmsg(db)))"); break }
            var row: Row = [:]
            for c in 0..<sqlite3_column_count(stmt) {
                let name = String(cString: sqlite3_column_name(stmt, c))
                switch sqlite3_column_type(stmt, c) {
                case SQLITE_INTEGER: row[name] = Int(sqlite3_column_int64(stmt, c))
                case SQLITE_FLOAT: row[name] = sqlite3_column_double(stmt, c)
                case SQLITE_TEXT: row[name] = String(cString: sqlite3_column_text(stmt, c))
                default: row[name] = NSNull()
                }
            }
            rows.append(row)
        }
        return rows
    }

    @discardableResult
    func run(_ sql: String, _ args: [Any?] = []) -> Int64 {
        lock.lock(); defer { lock.unlock() }
        query(sql, args)
        return sqlite3_last_insert_rowid(db)
    }

    // MARK: settings
    func settings() -> [String: Any] {
        var out = Config.defaults
        for r in query("SELECT key, value FROM settings") {
            if let k = r["key"] as? String, let v = r["value"] as? String, let parsed = JSON.decode(v) {
                out[k] = parsed
            }
        }
        var sc = Config.defaults["shortcuts"] as! [String: Any]
        for (k, v) in (out["shortcuts"] as? [String: Any]) ?? [:] { sc[k] = v }
        out["shortcuts"] = sc
        return out
    }

    func setSetting(_ key: String, _ value: Any?) {
        run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [key, JSON.encode(value ?? NSNull())])
    }

    // MARK: dictionary, replacements, snippets
    func words() -> [Row] { query("SELECT word, created FROM dictionary ORDER BY created DESC") }
    func wordList() -> [String] { query("SELECT word FROM dictionary ORDER BY word").compactMap { $0["word"] as? String } }

    func addWord(_ w: String) {
        let w = w.trimmingCharacters(in: .whitespacesAndNewlines)
        if !w.isEmpty { run("INSERT OR IGNORE INTO dictionary(word, created) VALUES(?, ?)", [w, Date().timeIntervalSince1970]) }
    }
    func deleteWord(_ w: String) { run("DELETE FROM dictionary WHERE word = ?", [w]) }

    func replacements() -> [Row] { query("SELECT heard, wanted FROM replacements ORDER BY heard") }
    func setReplacement(_ heard: String, _ wanted: String) {
        let h = heard.trimmingCharacters(in: .whitespacesAndNewlines), w = wanted.trimmingCharacters(in: .whitespacesAndNewlines)
        if !h.isEmpty && !w.isEmpty {
            run("INSERT INTO replacements(heard, wanted) VALUES(?, ?) ON CONFLICT(heard) DO UPDATE SET wanted = excluded.wanted", [h, w])
        }
    }
    func deleteReplacement(_ h: String) { run("DELETE FROM replacements WHERE heard = ?", [h]) }

    func snippets() -> [Row] { query("SELECT trigger, expansion, uses FROM snippets ORDER BY trigger") }
    func setSnippet(_ trigger: String, _ expansion: String, oldTrigger: String? = nil) {
        let t = trigger.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !t.isEmpty, !expansion.isEmpty else { return }
        lock.lock(); defer { lock.unlock() }
        if let o = oldTrigger, o.lowercased() != t { run("DELETE FROM snippets WHERE trigger = ?", [o]) }
        run("INSERT INTO snippets(trigger, expansion) VALUES(?, ?) ON CONFLICT(trigger) DO UPDATE SET expansion = excluded.expansion", [t, expansion])
    }
    func deleteSnippet(_ t: String) { run("DELETE FROM snippets WHERE trigger = ?", [t]) }
    func snippetUsed(_ expansion: String) { run("UPDATE snippets SET uses = uses + 1 WHERE expansion = ?", [expansion]) }

    // MARK: dictations
    @discardableResult
    func addDictation(appName: String?, bundleID: String?, mode: String, style: String?, raw: String,
                      text: String, audioS: Double, whisperMs: Int?, llmMs: Int?) -> Row {
        let id = run("""
            INSERT INTO dictations(ts, app_name, bundle_id, mode, style, raw, text, words, audio_s, whisper_ms, llm_ms)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, [Date().timeIntervalSince1970, appName, bundleID, mode, style, raw, text,
                  text.split(whereSeparator: { $0.isWhitespace }).count, audioS, whisperMs, llmMs])
        return query("SELECT * FROM dictations WHERE id = ?", [Int(id)]).first ?? [:]
    }

    func history(query q: String = "", limit: Int = 50, beforeID: Int? = nil) -> [Row] {
        var sql = "SELECT * FROM dictations WHERE 1=1", args: [Any?] = []
        if !q.isEmpty {
            sql += " AND (text LIKE ? OR raw LIKE ? OR app_name LIKE ?)"
            args += Array(repeating: "%\(q)%", count: 3)
        }
        if let b = beforeID { sql += " AND id < ?"; args.append(b) }
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return query(sql, args)
    }

    func deleteDictation(_ id: Int) { run("DELETE FROM dictations WHERE id = ?", [id]) }
    func clearHistory() { run("DELETE FROM dictations") }

    func appsSeen() -> [Row] {
        query("""
            SELECT bundle_id, MAX(app_name) AS app_name, COUNT(*) AS n FROM dictations
            WHERE bundle_id IS NOT NULL GROUP BY bundle_id ORDER BY n DESC LIMIT 30
            """)
    }

    // MARK: stats
    func stats(typingWPM: Double = 40) -> Row {
        let tot = query("SELECT COUNT(*) n, COALESCE(SUM(words),0) w, COALESCE(SUM(audio_s),0) s FROM dictations")[0]
        let timed = query("SELECT COALESCE(SUM(words),0) w, COALESCE(SUM(audio_s),0) s FROM dictations WHERE audio_s > 0")[0]
        func num(_ v: Any?) -> Double { asDouble(v) ?? Double(asInt(v) ?? 0) }
        let tw = num(timed["w"]), ts = num(timed["s"])
        let wpm = ts > 5 ? Int((tw / (ts / 60)).rounded()) : 0
        let totW = num(tot["w"]), totS = num(tot["s"])
        let savedMin = max(0, totW / typingWPM - totS / 60)

        let cal = Calendar.current
        let today = cal.startOfDay(for: Date())
        let start = cal.date(byAdding: .day, value: -29, to: today)!
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        fmt.locale = Locale(identifier: "en_US_POSIX")
        var perDay: [String: Int] = [:]
        for r in query("SELECT date(ts, 'unixepoch', 'localtime') d, SUM(words) w FROM dictations WHERE ts >= ? GROUP BY d",
                       [start.timeIntervalSince1970]) {
            if let d = r["d"] as? String { perDay[d] = asInt(r["w"]) ?? 0 }
        }
        var days: [Row] = []
        for i in 0..<30 {
            let d = fmt.string(from: cal.date(byAdding: .day, value: i, to: start)!)
            days.append(["date": d, "words": perDay[d] ?? 0])
        }
        let active = Set(query("SELECT DISTINCT date(ts, 'unixepoch', 'localtime') d FROM dictations").compactMap { $0["d"] as? String })
        var streak = 0
        var d = today
        if !active.contains(fmt.string(from: today)) { d = cal.date(byAdding: .day, value: -1, to: today)! }
        while active.contains(fmt.string(from: d)) {
            streak += 1
            d = cal.date(byAdding: .day, value: -1, to: d)!
        }
        // Monday as the first day of the week, like Python's date.weekday().
        let weekday = (cal.component(.weekday, from: today) + 5) % 7
        let weekStart = cal.date(byAdding: .day, value: -weekday, to: today)!
        let week = asInt(query("SELECT COALESCE(SUM(words),0) w FROM dictations WHERE ts >= ?",
                               [weekStart.timeIntervalSince1970])[0]["w"]) ?? 0
        let top = query("""
            SELECT COALESCE(app_name, 'Unknown') app, SUM(words) words, COUNT(*) n
            FROM dictations GROUP BY app ORDER BY words DESC LIMIT 5
            """)
        return [
            "total_words": Int(totW), "dictations": asInt(tot["n"]) ?? 0, "audio_minutes": totS / 60,
            "wpm": wpm, "time_saved_min": savedMin, "streak": streak,
            "words_today": perDay[fmt.string(from: today)] ?? 0, "words_week": week,
            "days": days, "top_apps": top,
        ]
    }
}
