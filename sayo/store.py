"""SQLite database: dictation history, stats, dictionary, replacements, snippets, settings."""
import copy
import datetime as dt
import json
import sqlite3
import threading
import time

from . import config

SCHEMA = """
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


def _word_count(text: str) -> int:
    return len(text.split())


class Store:
    def __init__(self, path=config.DB_PATH):
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        if not path.exists() and path == config.DB_PATH and config.PREVIOUS_DB.exists():
            src = sqlite3.connect(str(config.PREVIOUS_DB))
            dst = sqlite3.connect(str(path))
            src.backup(dst)  # consistent copy, including anything still in the WAL
            src.close()
            dst.close()
        fresh = not path.exists()
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
        if fresh:
            self._seed()
        trigger, expansion = config.OLD_EXAMPLE_SNIPPET
        if any(r["trigger"] == trigger and r["expansion"] == expansion for r in self.snippets()):
            self.delete_snippet(trigger)

    # ------------------------------------------------------------- helpers
    def _q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _x(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args)

    def _seed(self):
        """First run: import anything from the earlier VTT prototype, else defaults."""
        legacy_cfg = config.LEGACY_DIR / "config.json"
        legacy_hist = config.LEGACY_DIR / "history.jsonl"
        snippets = dict(config.DEFAULT_SNIPPETS)
        if legacy_cfg.exists():
            try:
                old = json.loads(legacy_cfg.read_text())
                for w in old.get("dictionary") or []:
                    self.add_word(w)
                for h, w in (old.get("replacements") or {}).items():
                    self.set_replacement(h, w)
                snippets = old.get("snippets") or snippets
                for k in ("ai_cleanup", "sounds", "language", "llm_model", "whisper_model",
                          "show_idle_pill", "add_trailing_space", "restore_clipboard"):
                    if k in old:
                        self.set_setting(k, old[k])
            except Exception as e:  # noqa: BLE001
                print(f"[sayo] could not import old settings: {e}")
        for t, e in snippets.items():
            self.set_snippet(t, e)
        if legacy_hist.exists():
            for line in legacy_hist.read_text().splitlines():
                try:
                    h = json.loads(line)
                    self.add_dictation(ts=h["ts"], app_name=h.get("app"), bundle_id=None,
                                       mode=h.get("mode", "dictation"), style=None,
                                       raw=h.get("raw", h["text"]), text=h["text"],
                                       audio_s=0, whisper_ms=None, llm_ms=None)
                except Exception:  # noqa: BLE001
                    continue

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        out = copy.deepcopy(config.DEFAULTS)
        for r in self._q("SELECT key, value FROM settings"):
            try:
                out[r["key"]] = json.loads(r["value"])
            except json.JSONDecodeError:
                pass
        # Make sure new shortcut slots exist even if an older value was saved.
        out["shortcuts"] = {**config.DEFAULTS["shortcuts"], **(out.get("shortcuts") or {})}
        return out

    def set_setting(self, key, value):
        self._x("INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))

    def build_cfg(self) -> dict:
        """Everything the engine needs, as one dict."""
        cfg = self.settings()
        cfg["dictionary"] = [r["word"] for r in self._q("SELECT word FROM dictionary ORDER BY word")]
        cfg["replacements"] = {r["heard"]: r["wanted"] for r in self._q("SELECT * FROM replacements")}
        cfg["snippets"] = {r["trigger"]: r["expansion"] for r in self._q("SELECT * FROM snippets")}
        return cfg

    # ------------------------------------------------------------ dictionary
    def words(self):
        return self._q("SELECT word, created FROM dictionary ORDER BY created DESC")

    def add_word(self, word):
        word = word.strip()
        if word:
            self._x("INSERT OR IGNORE INTO dictionary(word, created) VALUES(?, ?)", (word, time.time()))

    def delete_word(self, word):
        self._x("DELETE FROM dictionary WHERE word = ?", (word,))

    def replacements(self):
        return self._q("SELECT heard, wanted FROM replacements ORDER BY heard")

    def set_replacement(self, heard, wanted):
        if heard.strip() and wanted.strip():
            self._x("INSERT INTO replacements(heard, wanted) VALUES(?, ?) "
                    "ON CONFLICT(heard) DO UPDATE SET wanted = excluded.wanted",
                    (heard.strip(), wanted.strip()))

    def delete_replacement(self, heard):
        self._x("DELETE FROM replacements WHERE heard = ?", (heard,))

    # -------------------------------------------------------------- snippets
    def snippets(self):
        return self._q("SELECT trigger, expansion, uses FROM snippets ORDER BY trigger")

    def set_snippet(self, trigger, expansion, old_trigger=None):
        trigger = trigger.strip().lower()
        if not trigger or not expansion:
            return
        with self.lock:
            if old_trigger and old_trigger.lower() != trigger:
                self.db.execute("DELETE FROM snippets WHERE trigger = ?", (old_trigger,))
            self.db.execute("INSERT INTO snippets(trigger, expansion) VALUES(?, ?) "
                            "ON CONFLICT(trigger) DO UPDATE SET expansion = excluded.expansion",
                            (trigger, expansion))

    def delete_snippet(self, trigger):
        self._x("DELETE FROM snippets WHERE trigger = ?", (trigger,))

    def snippet_used(self, expansion):
        self._x("UPDATE snippets SET uses = uses + 1 WHERE expansion = ?", (expansion,))

    # ------------------------------------------------------------ dictations
    def add_dictation(self, *, ts=None, app_name, bundle_id, mode, style, raw, text,
                      audio_s, whisper_ms, llm_ms) -> dict:
        ts = ts or time.time()
        cur = self._x(
            "INSERT INTO dictations(ts, app_name, bundle_id, mode, style, raw, text, words,"
            " audio_s, whisper_ms, llm_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ts, app_name, bundle_id, mode, style, raw, text, _word_count(text), audio_s,
             whisper_ms, llm_ms))
        return self._q("SELECT * FROM dictations WHERE id = ?", (cur.lastrowid,))[0]

    def history(self, query="", limit=50, before_id=None):
        sql, args = "SELECT * FROM dictations WHERE 1=1", []
        if query:
            sql += " AND (text LIKE ? OR raw LIKE ? OR app_name LIKE ?)"
            args += [f"%{query}%"] * 3
        if before_id:
            sql += " AND id < ?"
            args.append(before_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return self._q(sql, args)

    def delete_dictation(self, did):
        self._x("DELETE FROM dictations WHERE id = ?", (did,))

    def clear_history(self):
        self._x("DELETE FROM dictations")

    def apps_seen(self):
        return self._q(
            "SELECT bundle_id, MAX(app_name) AS app_name, COUNT(*) AS n FROM dictations "
            "WHERE bundle_id IS NOT NULL GROUP BY bundle_id ORDER BY n DESC LIMIT 30")

    # ----------------------------------------------------------------- stats
    def stats(self, typing_wpm=40) -> dict:
        tot = self._q("SELECT COUNT(*) n, COALESCE(SUM(words),0) w, COALESCE(SUM(audio_s),0) s "
                      "FROM dictations")[0]
        timed = self._q("SELECT COALESCE(SUM(words),0) w, COALESCE(SUM(audio_s),0) s "
                        "FROM dictations WHERE audio_s > 0")[0]
        wpm = round(timed["w"] / (timed["s"] / 60)) if timed["s"] > 5 else 0
        saved_min = max(0.0, tot["w"] / typing_wpm - tot["s"] / 60)

        today = dt.date.today()
        start = today - dt.timedelta(days=29)
        start_ts = time.mktime(start.timetuple())
        per_day = {r["d"]: r["w"] for r in self._q(
            "SELECT date(ts, 'unixepoch', 'localtime') d, SUM(words) w FROM dictations "
            "WHERE ts >= ? GROUP BY d", (start_ts,))}
        days = []
        for i in range(30):
            d = (start + dt.timedelta(days=i)).isoformat()
            days.append({"date": d, "words": per_day.get(d, 0)})

        active = {r["d"] for r in self._q(
            "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') d FROM dictations")}
        streak, d = 0, today
        if today.isoformat() not in active:
            d = today - dt.timedelta(days=1)  # streak survives until the day is over
        while d.isoformat() in active:
            streak += 1
            d -= dt.timedelta(days=1)

        week_start = time.mktime((today - dt.timedelta(days=today.weekday())).timetuple())
        week = self._q("SELECT COALESCE(SUM(words),0) w FROM dictations WHERE ts >= ?",
                       (week_start,))[0]["w"]
        top_apps = self._q(
            "SELECT COALESCE(app_name, 'Unknown') app, SUM(words) words, COUNT(*) n "
            "FROM dictations GROUP BY app ORDER BY words DESC LIMIT 5")
        return {
            "total_words": tot["w"], "dictations": tot["n"], "audio_minutes": tot["s"] / 60,
            "wpm": wpm, "time_saved_min": saved_min, "streak": streak,
            "words_today": per_day.get(today.isoformat(), 0), "words_week": week,
            "days": days, "top_apps": top_apps,
        }
