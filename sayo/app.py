"""Phono Type (formerly Sayo) — local hold-to-talk dictation for macOS. Menu bar app + dashboard."""
import os
import plistlib
import queue
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import objc
import rumps
import sounddevice as sd
from AppKit import (
    NSApplication, NSApplicationActivationPolicyAccessory, NSPasteboard, NSPasteboardTypeString,
    NSWorkspace,
)
from Foundation import NSURL
from PyObjCTools import AppHelper

from . import brand, config, keys, models, system
from .audio import Recorder, is_silent, normalize
from .dashboard import Dashboard
from .engine import Engine, MissingModel, apply_snippets
from .hotkey import ALL_MODS, FN, IDLE, Hotkey, label
from .overlay import Overlay
from .store import Store

LOG_PATH = config.LOG_DIR / "sayo.log"
LOGIN_AGENT = Path.home() / "Library" / "LaunchAgents" / f"{config.BUNDLE_ID}.login.plist"

LANGUAGES = [[None, "Auto-detect"], ["en", "English"], ["es", "Spanish"], ["fr", "French"],
             ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"], ["nl", "Dutch"],
             ["sv", "Swedish"], ["pl", "Polish"], ["uk", "Ukrainian"], ["ru", "Russian"],
             ["tr", "Turkish"], ["ar", "Arabic"], ["he", "Hebrew"], ["hi", "Hindi"],
             ["ja", "Japanese"], ["ko", "Korean"], ["zh", "Chinese"]]
UNLOAD_CHOICES = [[0, "Never"], [5, "After 5 minutes"], [15, "After 15 minutes"],
                  [60, "After 1 hour"]]
# Plain keys that would break normal typing if used as a shortcut on their own.
UNSAFE_BARE_KEYS = set(range(0, 51)) | {36, 48, 49, 51, 53}

_APP = None


def on_main(fn, *args, **kwargs):
    if kwargs:
        AppHelper.callAfter(lambda: fn(*args, **kwargs))
    else:
        AppHelper.callAfter(fn, *args)


def _install_reopen_handler():
    """Clicking the app in the Dock, Finder or Spotlight while running opens the dashboard."""

    class NSApp(objc.Category(rumps.rumps.NSApp)):  # category name must match the class
        def applicationShouldHandleReopen_hasVisibleWindows_(self, sender, has_windows):
            if _APP is not None:
                _APP.open_dashboard()
            return True


_install_reopen_handler()


class Sayo(rumps.App):
    def __init__(self, background=False):
        super().__init__(config.DISPLAY_NAME, title=None, quit_button=None)
        self.background = background
        self.store = Store()
        self.cfg = self.store.build_cfg()
        self.recorder = Recorder(self.cfg.get("input_device"))
        self.engine = Engine(self.cfg)
        self.jobs: queue.Queue = queue.Queue()
        self.session: dict | None = None
        self.overlay: Overlay | None = None
        self.hotkey: Hotkey | None = None
        self.dashboard = Dashboard(self)
        self.status = {"text": "Starting…", "level": "busy"}
        self.loading = False
        self.pending_switch: dict[str, str] = {}   # kind -> model to switch to once downloaded
        self.downloads = models.Downloads(self._dl_progress, self._dl_finished)
        self.capture_lock = threading.Lock()   # orders mic start/stop for one session
        self.failed = None                     # (session, audio) of the last dictation that failed
        self.switch_from: dict[str, str] = {}  # setting -> model we switched away from, until the new one loads

        self.status_item = rumps.MenuItem("Starting…")
        self.cleanup_item = rumps.MenuItem("AI Cleanup", callback=self.toggle_cleanup)
        self.cleanup_item.state = int(bool(self.cfg["ai_cleanup"]))
        self.recent_menu = rumps.MenuItem("Recent")
        self.menu = [
            rumps.MenuItem(f"Open {config.DISPLAY_NAME}", callback=lambda _: self.open_dashboard(),
                           key=","),
            self.status_item,
            None,
            self.cleanup_item,
            self.recent_menu,
            rumps.MenuItem("Retry Last Dictation", callback=lambda _: self.retry_failed()),
            None,
            rumps.MenuItem(f"Quit {config.DISPLAY_NAME}", callback=lambda _: rumps.quit_application(),
                           key="q"),
        ]
        self._rebuild_recent()

        threading.Thread(target=self._worker, daemon=True, name="sayo-models").start()
        self.jobs.put(("load",))
        self._boot_timer = rumps.Timer(self._boot, 0.2)
        self._boot_timer.start()

    # ------------------------------------------------------------------ boot
    def _boot(self, timer):
        timer.stop()
        try:
            self._nsapp.nsstatusitem.button().setImage_(brand.menubar_image())
            self._nsapp.nsstatusitem.button().setTitle_("")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.overlay = Overlay(self.recorder.levels, self.cfg.get("show_idle_pill", True),
                               position=self.cfg.get("pill_position"),
                               on_click=self.on_pill_click, on_move=self._pill_moved)
        self._install_hotkey()
        self._idle_timer = rumps.Timer(self._check_idle, 30)
        self._idle_timer.start()
        first_run = self.store.stats()["dictations"] < 3
        if not self.background or first_run:
            self.open_dashboard()

    def _install_hotkey(self, timer=None):
        if config.MAS:
            return self._install_hotkey_mas(timer)
        if not system.accessibility_trusted(prompt=timer is None):
            self._set_status("Needs Accessibility permission", "err", fix="accessibility")
            if timer is None:
                self._perm_timer = rumps.Timer(self._install_hotkey, 2.0)
                self._perm_timer.start()
            return
        if timer is not None:
            timer.stop()
        self.hotkey = Hotkey(
            self.cfg["shortcuts"], self.on_start, self.on_stop, self.on_cancel, self.on_lock,
            self.on_command, self.cfg["min_hold_seconds"], self.cfg["double_tap_seconds"])
        if not self.hotkey.install():
            self._set_status("Can't read the keyboard — check Input Monitoring", "err", fix="input_monitoring")
            return
        if self.engine.ready:
            self._set_ready()

    def _install_hotkey_mas(self, timer=None):
        """Sandboxed edition: a listen-only tap needs Input Monitoring, not Accessibility.
        Auto-paste separately needs the post-event grant; without it text is copied only."""
        if not system.listen_access(prompt=timer is None):
            self._set_status("Needs Input Monitoring permission", "err", fix="input_monitoring")
            if timer is None:
                self._perm_timer = rumps.Timer(self._install_hotkey, 2.0)
                self._perm_timer.start()
            return
        if timer is not None:
            timer.stop()
        if self.cfg.get("auto_paste", True):
            system.post_access(prompt=True)  # one-time system prompt; falls back to copy
        self.hotkey = Hotkey(
            self.cfg["shortcuts"], self.on_start, self.on_stop, self.on_cancel, self.on_lock,
            self.on_command, self.cfg["min_hold_seconds"], self.cfg["double_tap_seconds"],
            listen_only=True)
        if not self.hotkey.install():
            self.hotkey = None
            self._set_status("Can't read the keyboard — check Input Monitoring", "err",
                             fix="input_monitoring")
            return
        if self.engine.ready:
            self._set_ready()

    def _shortcut_labels(self):
        return {k: {"label": label(v)} for k, v in self.cfg["shortcuts"].items() if v}

    def _set_status(self, text, level="busy", fix=None):
        """fix names the permission to repair ("accessibility" or "input_monitoring"); the
        dashboard status and the menu item become clickable and open it."""
        if self.status.get("text") != text:
            print(f"[sayo] {text}")
        self.status = {"text": text, "level": level, "fix": fix}
        self.status_item.title = f"{text} — Click to Fix" if fix else text
        self.status_item.set_callback((lambda _: self.api_fix(fix)) if fix else None)
        self.dashboard.emit("status", {**self.status, "shortcuts": self._shortcut_labels()})

    def _set_ready(self):
        self._set_status(f"Ready — hold {label(self.cfg['shortcuts']['dictate'])}", "ok")

    def open_dashboard(self):
        self.dashboard.show()

    def refresh_cfg(self):
        # Update in place, never emptying it: the worker thread reads this dict.
        new = self.store.build_cfg()
        self.cfg.update(new)
        for k in [k for k in self.cfg if k not in new]:
            self.cfg.pop(k, None)
        if self.hotkey:
            self.hotkey.shortcuts = self.cfg["shortcuts"]
            self.hotkey.min_hold = self.cfg["min_hold_seconds"]
            self.hotkey.double_tap = self.cfg["double_tap_seconds"]
        self.cleanup_item.state = int(bool(self.cfg["ai_cleanup"]))

    # --------------------------------------------------------- key handlers
    # Called on the main thread from the event tap; keep them fast.
    def on_start(self, command=False, locked=False):
        name, bundle = system.frontmost_app()
        self.session = {"command": command, "locked": locked, "app": name, "bundle": bundle,
                        "pid": system.frontmost_pid(), "selection": None,
                        "selection_done": threading.Event(), "stopped": False,
                        "t0": time.monotonic()}
        self._sound("Tink")
        self.engine.last_used = time.monotonic()
        if not self.engine.ready and not self.loading:
            self.jobs.put(("load",))   # reload while you talk; the dictation waits for it
        self.overlay.set_state("command" if command else ("locked" if locked else "listening"))
        threading.Thread(target=self._begin_capture, args=(self.session,), daemon=True).start()

    def _begin_capture(self, session):
        with self.capture_lock:
            if session["stopped"]:   # released or cancelled before the mic opened
                session["selection_done"].set()
                return
            try:
                self.recorder.start()
            except Exception as e:  # noqa: BLE001
                print(f"[sayo] mic error: {e}")
                session["selection_done"].set()
                on_main(self._flash_error, "Microphone unavailable", session)
                return
        if session["command"]:
            self._grab_selection(session)
        else:
            session["selection_done"].set()

    def _grab_selection(self, session):
        try:
            session["selection"] = system.selected_text()
        finally:
            session["selection_done"].set()

    def _stop_capture(self, session):
        """Close the mic for this session and return its audio."""
        with self.capture_lock:
            if session is not None:
                session["stopped"] = True
            return self.recorder.stop()

    def on_pill_click(self):
        if self.hotkey is not None:
            self.hotkey.click()
        elif self.session is None:
            self.on_start(command=False, locked=True)
        elif self.session.get("locked"):
            self.on_stop()

    def _pill_moved(self, position):
        self.cfg["pill_position"] = position
        self.store.set_setting("pill_position", position)

    def on_lock(self):
        if self.session:
            self.session["locked"] = True
            if not self.session["command"]:
                self.overlay.set_state("locked")

    def on_command(self):
        if self.session and not self.session["command"]:
            self.session["command"] = True
            self.overlay.set_state("command")
            s = self.session
            s["selection_done"].clear()
            threading.Thread(target=self._grab_selection, args=(s,), daemon=True).start()

    def on_stop(self):
        session, self.session = self.session, None
        if session is not None:
            session["stopped"] = True
        self._sound("Pop")
        self.overlay.set_state("processing")

        def finish():
            audio = self._stop_capture(session)
            self.jobs.put(("process", session, audio))

        threading.Thread(target=finish, daemon=True).start()

    def on_cancel(self, quiet=False):
        session, self.session = self.session, None
        if session is not None:
            session["stopped"] = True
        if not quiet:
            self._sound("Funk")
        self.overlay.set_state("idle")
        threading.Thread(target=self._stop_capture, args=(session,), daemon=True).start()

    # ------------------------------------------------------------- worker
    def _worker(self):
        while True:
            job = self.jobs.get()
            try:
                if job[0] == "load":
                    self._load_job()
                elif job[0] == "delete":
                    if (job[1] not in (self.cfg.get("whisper_model"), self.cfg.get("llm_model"))
                            and job[1] not in self.downloads.active):
                        freed = models.delete(job[1], sweep_blobs=not self.downloads.active)
                        print(f"[sayo] deleted {job[1]} ({freed / 1e9:.1f} GB)")
                        on_main(self.dashboard.emit, "models_changed", {})
                elif job[0] == "cleanup":
                    in_use = (self.cfg.get("whisper_model"), self.cfg.get("llm_model"))
                    freed = 0
                    for m in models.CATALOG:
                        if (models.downloadable(m["id"]) and m["id"] not in in_use
                                and m["id"] not in self.downloads.active and models.disk_size(m["id"])):
                            freed += models.delete(m["id"], sweep_blobs=False)
                    if not self.downloads.active:
                        freed += models.sweep()
                    print(f"[sayo] cleanup freed {freed / 1e9:.1f} GB")
                    on_main(self.dashboard.emit, "models_changed", {"freed": freed})
                elif job[0] == "unload":
                    if self.engine.ready and self.session is None:
                        self.engine.unload()
                        print("[sayo] models unloaded to free memory")
                        on_main(self._set_ready)
                        on_main(self.dashboard.emit, "models_changed", {})
                elif job[0] == "process":
                    if not self.engine.ready:
                        self._load_job()
                    if self.engine.ready:
                        self._process(job[1], job[2])
                        self.engine.last_used = time.monotonic()
                    else:
                        self._keep_failed(job[1], job[2])
                        on_main(self._flash_error, self._not_ready_message(), job[1])
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                if job[0] == "process":
                    self._keep_failed(job[1], job[2])
                    on_main(self._flash_error, f"Dictation failed: {e} — Retry Last Dictation is in the menu", job[1])
                else:
                    on_main(self._flash_error, f"Error: {e}")

    def _load_job(self):
        if self.engine.ready:
            return
        if not getattr(self, "_adopted", False):
            models.adopt_shared_cache()
            self._adopted = True
        self.loading = True
        try:
            self.engine.load(status=lambda s: on_main(self._set_status, s, "busy"))
            on_main(self._loaded)
            # A switch worked: now it's safe to delete the model we switched away from.
            for key, old in list(self.switch_from.items()):
                new = self.cfg.get(key)
                if (self.cfg.get("auto_delete_models", True) and old and old != new
                        and models.downloadable(old) and models.downloadable(new)):
                    self.jobs.put(("delete", old))
            self.switch_from.clear()
        except MissingModel as e:
            # First run, or a model was deleted: fetch it, then load.
            for repo in e.repos:
                self.downloads.start(repo)
            on_main(self._set_status, "Downloading models…", "busy")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.engine.unload()
            if self.switch_from:
                # The new model didn't work: go back to the one that did.
                names = ", ".join(models.BY_ID.get(self.cfg.get(k), {}).get("name", "model")
                                  for k in self.switch_from)
                for key, old in self.switch_from.items():
                    self.store.set_setting(key, old)
                self.switch_from.clear()
                self.cfg.update(self.store.build_cfg())
                on_main(self._set_status, f"Couldn't use {names}: {str(e)[:80]}. Switched back.", "err")
                on_main(self.dashboard.emit, "models_changed", {})
                self.jobs.put(("load",))
            else:
                on_main(self._set_status, f"Couldn't load models: {str(e)[:100]}", "err")
        finally:
            self.loading = False

    def _keep_failed(self, session, audio):
        if session is not None and audio is not None and len(audio):
            self.failed = (session, audio)

    def _not_ready_message(self):
        if self.downloads.active:
            done = sum(d["done"] for d in self.downloads.active.values())
            total = sum(d["total"] for d in self.downloads.active.values()) or 1
            return f"Still downloading models ({100 * done // total}%). Your dictation is saved: use Retry Last Dictation."
        return "Models aren't loaded. Your dictation is saved: use Retry Last Dictation."

    def retry_failed(self):
        if not self.failed:
            rumps.notification(config.DISPLAY_NAME, "", "Nothing to retry.", sound=False)
            return
        session, audio = self.failed
        self.failed = None
        # Paste into whatever app is in front now: the user chose to retry here.
        name, bundle = system.frontmost_app()
        session = {**session, "app": name, "bundle": bundle, "pid": system.frontmost_pid()}
        self.overlay.set_state("processing")
        self.jobs.put(("process", session, audio))

    def _check_idle(self, _timer):
        mins = self.cfg.get("unload_after_minutes", 15) or 0
        if (mins and self.engine.ready and not self.loading and self.session is None
                and time.monotonic() - self.engine.last_used > mins * 60):
            self.jobs.put(("unload",))

    # ---------------------------------------------------------- model files
    def _dl_progress(self, repo, done, total):
        on_main(self.dashboard.emit, "model_progress", {"id": repo, "done": done, "total": total})
        name = models.BY_ID.get(repo, {}).get("name", repo)
        pct = int(100 * done / total) if total else 0
        if not self.engine.ready:
            on_main(self._set_status, f"Downloading {name}… {pct}%", "busy")

    def _dl_finished(self, repo, error):
        on_main(self._after_download, repo, error)

    def _after_download(self, repo, error):
        if error:
            self._set_status(f"Download failed: {models.BY_ID.get(repo, {}).get('name', repo)} — "
                             "pick it again in Settings to retry", "err")
            print(f"[sayo] download {repo} failed: {error}")
            for kind, pending in list(self.pending_switch.items()):
                if pending == repo:
                    self.pending_switch.pop(kind)
        else:
            kind = models.BY_ID.get(repo, {}).get("kind")
            if kind and self.pending_switch.get(kind) == repo:
                self.pending_switch.pop(kind)
                self._switch_model(repo)
            elif not self.engine.ready and not self.downloads.active:
                self.jobs.put(("load",))
        self.dashboard.emit("models_changed", {})

    def _switch_model(self, repo):
        m = models.BY_ID[repo]
        key = "whisper_model" if m["kind"] == "speech" else "llm_model"
        old = self.cfg.get(key)
        if old == repo:
            return
        # Deleted (if that setting is on, and only local-for-local) once the new one loads.
        self.switch_from.setdefault(key, old)
        self.store.set_setting(key, repo)
        self.refresh_cfg()
        self.engine.ready = False
        self.jobs.put(("load",))
        self.dashboard.emit("models_changed", {})

    def _loaded(self):
        if self.hotkey is not None:
            self._set_ready()
        else:
            self._set_status("Models ready — waiting for permissions", "err")

    def _process(self, session, audio: np.ndarray):
        if session is None:
            return
        if len(audio) > 16000 * 0.5 and not np.any(audio):
            on_main(self._flash_error, f"Mic is silent — allow Microphone access for {config.APP_NAME}", session)
            return
        if is_silent(audio):
            on_main(self._back_to_idle)
            return
        audio_s = len(audio) / 16000
        session["selection_done"].wait(1.5)   # Command Mode: the selection is read in parallel
        t0 = time.perf_counter()
        raw = self.engine.transcribe(normalize(audio))
        t1 = time.perf_counter()
        if not raw:
            on_main(self._back_to_idle)
            return

        style = None
        if session["command"]:
            try:
                text = self.engine.command(raw, session.get("selection"), session["app"])
            except Exception as e:  # noqa: BLE001 - offline, bad key… keep what was said
                print(f"[sayo] command failed: {e}")
                self.store.add_dictation(
                    app_name=session["app"], bundle_id=session["bundle"], mode="command", style=None,
                    raw=raw, text=raw, audio_s=audio_s, whisper_ms=int((t1 - t0) * 1000), llm_ms=0)
                on_main(self._rebuild_recent)
                on_main(self._flash_error, f"Command failed: {str(e)[:80]}. Your words are in History.", session)
                return
            mode = "command"
        else:
            snippets = self.cfg.get("snippets") or {}
            snip = apply_snippets(self.cfg, raw)
            if snip != raw and snip in snippets.values():
                text = snip
                self.store.snippet_used(snip)
            else:
                style = config.style_for(self.cfg, session["bundle"])
                text = apply_snippets(self.cfg, self.engine.cleanup(raw, style, session["app"]))
                err = getattr(self.engine, "last_error", None)
                if err:
                    self.engine.last_error = None
                    on_main(self._set_status, f"Cleanup failed, used basic tidy: {err[:90]}", "err")
            mode = "dictation"
            if self.cfg.get("add_trailing_space") and text and text[-1] in ".!?,:;":
                text += " "
        t2 = time.perf_counter()
        print(f"[sayo] {audio_s:.1f}s audio | whisper {(t1 - t0) * 1000:.0f} ms"
              f" | llm {(t2 - t1) * 1000:.0f} ms | {raw!r} -> {text!r}")

        if text.strip():
            if session.get("pid") and system.frontmost_pid() != session["pid"]:
                # You switched apps while it was working: don't type into the wrong one.
                system.copy_text(text)
                on_main(rumps.notification, config.DISPLAY_NAME, "",
                        f"Copied to the clipboard: you switched away from {session['app'] or 'the app'}.",
                        sound=False)
            else:
                pasted = system.paste_text(text, restore=self.cfg.get("restore_clipboard", True),
                                           auto_paste=self.cfg.get("auto_paste", True))
                if not pasted:
                    on_main(self._copied_only)
            row = self.store.add_dictation(
                app_name=session["app"], bundle_id=session["bundle"], mode=mode, style=style,
                raw=raw, text=text.strip(), audio_s=audio_s,
                whisper_ms=int((t1 - t0) * 1000), llm_ms=int((t2 - t1) * 1000))
            on_main(self._after_dictation, row)
        on_main(self._back_to_idle)

    def _copied_only(self):
        rumps.notification(config.DISPLAY_NAME, "", "Copied — press ⌘V to paste", sound=False)

    def _after_dictation(self, row):
        self._rebuild_recent()
        self.dashboard.emit("dictation", row)

    # ------------------------------------------------------------------ UI
    def _back_to_idle(self):
        if self.hotkey is None or self.hotkey.state == IDLE:
            self.overlay.set_state("idle")

    def _flash_error(self, message, session=None):
        """Show an error. session is the dictation it belongs to: an error from an earlier
        dictation must not cut off one that is recording now."""
        self._sound("Basso")
        print(f"[sayo] {message}")
        rumps.notification(config.DISPLAY_NAME, "", message, sound=False)
        if self.session is not None and session is not self.session:
            return
        if self.session is not None:
            self.on_cancel(quiet=True)
        if self.hotkey:
            self.hotkey.reset()
        self.session = None
        self.overlay.set_state("error")
        rumps.Timer(lambda t: (t.stop(), self._back_to_idle()), 1.2).start()

    def _sound(self, name):
        if self.cfg.get("sounds", True):
            system.play(name)

    def _rebuild_recent(self):
        if self.recent_menu._menu is not None:
            self.recent_menu.clear()
        rows = self.store.history(limit=8)
        if not rows:
            self.recent_menu.add(rumps.MenuItem("Nothing yet"))
            return
        for r in rows:
            text = r["text"].replace("\n", " ")
            item = rumps.MenuItem(text if len(text) <= 56 else text[:53] + "…",
                                  callback=self._copy_recent)
            item._sayo_text = r["text"]
            self.recent_menu.add(item)

    def _copy_recent(self, item):
        self.api_copy(item._sayo_text)

    def toggle_cleanup(self, item):
        self.api_set_setting("ai_cleanup", not bool(item.state))

    # ============================================================ dashboard API
    def api_ready(self):
        return True

    def api_overview(self):
        return {"stats": self.store.stats(self.cfg.get("typing_wpm", 40)),
                "recent": self.store.history(limit=5),
                "status": {**self.status, "shortcuts": self._shortcut_labels()},
                "typing_wpm": self.cfg.get("typing_wpm", 40)}

    def api_history(self, query="", before_id=None):
        return self.store.history(query=query, before_id=before_id, limit=50)

    def api_delete_dictation(self, id):  # noqa: A002
        self.store.delete_dictation(id)
        self._rebuild_recent()

    def api_clear_history(self):
        self.store.clear_history()
        self._rebuild_recent()

    def api_copy(self, text):
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)

    # dictionary / replacements / snippets
    def api_dictionary(self):
        return {"words": self.store.words(), "replacements": self.store.replacements()}

    def api_add_word(self, word):
        self.store.add_word(word)
        self.refresh_cfg()

    def api_delete_word(self, word):
        self.store.delete_word(word)
        self.refresh_cfg()

    def api_set_replacement(self, heard, wanted):
        self.store.set_replacement(heard, wanted)
        self.refresh_cfg()

    def api_delete_replacement(self, heard):
        self.store.delete_replacement(heard)
        self.refresh_cfg()

    def api_snippets(self):
        return self.store.snippets()

    def api_set_snippet(self, trigger, expansion, old_trigger=None):
        self.store.set_snippet(trigger, expansion, old_trigger)
        self.refresh_cfg()

    def api_delete_snippet(self, trigger):
        self.store.delete_snippet(trigger)
        self.refresh_cfg()

    # styles
    def api_styles(self):
        apps = self.store.apps_seen()
        for a in apps:
            a["style"] = config.style_for(self.cfg, a["bundle_id"])
        return {"prompts": self.cfg["style_prompts"], "apps": apps}

    def api_set_style_prompt(self, style, text):
        prompts = dict(self.cfg["style_prompts"])
        prompts[style] = text.strip() or config.DEFAULTS["style_prompts"].get(style, "")
        self.store.set_setting("style_prompts", prompts)
        self.refresh_cfg()

    def api_set_app_style(self, bundle_id, style):
        styles = {k: [b for b in v if b != bundle_id] for k, v in self.cfg["styles"].items()}
        if style != "default":
            styles.setdefault(style, []).insert(0, bundle_id)
        self.store.set_setting("styles", styles)
        self.refresh_cfg()

    # settings
    def api_settings(self):
        try:
            mics = sorted({d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0})
        except Exception:  # noqa: BLE001
            mics = []
        values = {k: self.cfg.get(k) for k in (
            "ai_cleanup", "sounds", "show_idle_pill", "add_trailing_space", "restore_clipboard",
            "input_device", "language", "unload_after_minutes", "auto_delete_models",
            "openai_model", "auto_paste")}
        values["launch_at_login"] = launch_at_login_enabled()
        add = lambda opts, cur: opts if any(o[0] == cur for o in opts) else opts + [[cur, cur]]  # noqa: E731
        return {
            "values": values,
            "shortcuts": {k: ({"label": label(v)} if v else None) for k, v in self.cfg["shortcuts"].items()},
            "mics": mics,
            "languages": LANGUAGES,
            "unload_choices": UNLOAD_CHOICES,
            "accessibility": system.accessibility_trusted(prompt=False),
            "db_path": str(config.DB_PATH),
            "edition": "mas" if config.MAS else "direct",
        }

    def api_set_setting(self, key, value):
        if key == "launch_at_login":
            set_launch_at_login(bool(value))
            return
        old = self.cfg.get(key)
        self.store.set_setting(key, value)
        self.refresh_cfg()
        if key == "show_idle_pill" and self.overlay:
            self.overlay.show_idle = bool(value)
            self._back_to_idle()
        elif key == "input_device":
            self.recorder.device = value
        elif key == "openai_model":
            self.engine._clients.pop("openai", None)
        elif key in ("whisper_model", "llm_model") and value != old:
            self.engine.ready = False
            self.jobs.put(("load",))

    # models
    def api_models(self):
        in_use = {self.cfg.get("whisper_model"), self.cfg.get("llm_model")}
        out = []
        for m in models.CATALOG:
            dl = self.downloads.active.get(m["id"])
            size = models.disk_size(m["id"])
            local = models.downloadable(m["id"])
            out.append({**m, "installed": (bool(size) and models.local_path(m["id"]) is not None) if local else True,
                        "local": local,
                        "needs_key": m["provider"] in models.CLOUD_PROVIDERS and not keys.get(m["provider"])
                        and not (m["provider"] == "claude" and os.environ.get("ANTHROPIC_API_KEY")),
                        "disk_bytes": size, "in_use": m["id"] in in_use,
                        "pending": m["id"] in self.pending_switch.values(),
                        "downloading": {"done": dl["done"], "total": dl["total"]} if dl else None})
        total = sum(m["disk_bytes"] for m in out)
        unused = sum(m["disk_bytes"] for m in out if not m["in_use"] and not m["downloading"])
        return {"models": out, "total_bytes": total, "folder": str(models.MODELS_DIR),
                "loaded": self.engine.ready, "unused_bytes": unused, "openai_model": self.cfg.get("openai_model"),
                "keys": {p: keys.masked(p) for p in keys.PROVIDERS}}

    def api_set_key(self, provider, key):
        keys.set(provider, key)
        self.engine._clients.pop(provider, None)
        self.dashboard.emit("models_changed", {})

    def api_use_model(self, id):
        if id not in models.BY_ID:
            raise ValueError("unknown model")
        if models.local_path(id):
            self._switch_model(id)
        else:
            self.pending_switch[models.BY_ID[id]["kind"]] = id
            self.downloads.start(id)
        self.dashboard.emit("models_changed", {})

    def api_delete_model(self, id):
        if not models.downloadable(id):
            raise ValueError("Nothing to delete: this engine has no files on disk.")
        if id in (self.cfg.get("whisper_model"), self.cfg.get("llm_model")):
            raise ValueError("That model is in use. Switch to another one first.")
        self.jobs.put(("delete", id))

    def api_cleanup_models(self):
        self.jobs.put(("cleanup",))

    def api_free_memory(self):
        self.jobs.put(("unload",))

    def api_reveal_models(self):
        models.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(models.MODELS_DIR)))

    def api_record_shortcut(self, name):
        if not self.hotkey:
            return False

        def done(binding):
            error = None
            if binding is not None:
                bare = binding["type"] == "key" and not (binding["mods"] & (ALL_MODS & ~FN))
                if bare and binding["key"] in UNSAFE_BARE_KEYS:
                    error = "Pick a modifier (fn, ⌥, ⌘…), an F-key, or a key combined with modifiers."
                else:
                    shortcuts = dict(self.cfg["shortcuts"])
                    for k, v in shortcuts.items():  # one action per shortcut
                        if k != name and v == binding:
                            shortcuts[k] = None
                    shortcuts[name] = binding
                    self.store.set_setting("shortcuts", shortcuts)
                    self.refresh_cfg()
                    if self.engine.ready:
                        self._set_ready()
            self.dashboard.emit("shortcut_recorded", {"name": name, "error": error})

        self.hotkey.capture(done)
        return True

    def api_cancel_record(self):
        if self.hotkey:
            self.hotkey.cancel_capture()

    def api_clear_shortcut(self, name):
        if name == "dictate":
            return
        shortcuts = dict(self.cfg["shortcuts"])
        shortcuts[name] = None
        self.store.set_setting("shortcuts", shortcuts)
        self.refresh_cfg()

    def api_open_accessibility(self):
        self.api_fix("accessibility")

    def api_fix(self, fix=None):
        """Ask macOS for the missing permission (its own prompt adds the app to the list) and
        open the matching System Settings page, with the app in front so it is easy to find."""
        fix = fix or self.status.get("fix") or "accessibility"
        if fix == "accessibility":
            system.accessibility_trusted(prompt=True)
            pane = "Privacy_Accessibility"
        else:
            if config.MAS:
                system.listen_access(prompt=True)
            pane = "Privacy_ListenEvent"
        _open_url(f"x-apple.systempreferences:com.apple.preference.security?{pane}")

    def api_reveal_data(self):
        # NSWorkspace instead of /usr/bin/open: works the same inside the App Sandbox.
        NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(
            [NSURL.fileURLWithPath_(str(config.DB_PATH))])

    def api_open_logs(self):
        if config.MAS:  # Console can't be launched with a file from the sandbox reliably
            NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(
                [NSURL.fileURLWithPath_(str(LOG_PATH))])
        else:
            subprocess.Popen(["open", "-a", "Console", str(LOG_PATH)])


def _open_url(url: str):
    NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))


def _login_service():
    from ServiceManagement import SMAppService

    return SMAppService.mainAppService()


def launch_at_login_enabled() -> bool:
    if config.MAS:
        return _login_service().status() == 1  # SMAppServiceStatusEnabled
    return LOGIN_AGENT.exists()


def set_launch_at_login(enabled: bool):
    """A per-user LaunchAgent that opens the app quietly (no dashboard) at login.
    The sandboxed edition can't write ~/Library/LaunchAgents; it registers itself as a
    login item with SMAppService instead (macOS 13+)."""
    if config.MAS:
        svc = _login_service()
        ok, err = (svc.registerAndReturnError_(None) if enabled
                   else svc.unregisterAndReturnError_(None))
        if not ok:
            print(f"[sayo] login item: {err}")
        return
    if not enabled:
        LOGIN_AGENT.unlink(missing_ok=True)
        return
    bundle = os.environ.get("SAYO_BUNDLE") or str(Path.home() / "Applications" / f"{config.APP_NAME}.app")
    LOGIN_AGENT.parent.mkdir(parents=True, exist_ok=True)
    with open(LOGIN_AGENT, "wb") as f:
        plistlib.dump({
            "Label": f"{config.BUNDLE_ID}.login",
            "ProgramArguments": ["/usr/bin/open", "-g", "-a", bundle, "--args", "--background"],
            "RunAtLoad": True,
        }, f)


def _single_instance_or_exit():
    """Safeguard 3: only one copy of the app may run. A second launch exits at once."""
    import fcntl

    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(config.APP_DIR / "app.lock"), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("[sayo] already running; exiting")
        sys.exit(0)
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd  # keep open for the life of the process


def _use_real_python_for_children():
    """Safeguard 2: helper processes must run plain Python, never this app binary."""
    import multiprocessing

    bundled = os.environ.get("SAYO_PYTHON")  # MAS bundle: Contents/Helpers/sayo-python
    if bundled and os.path.exists(bundled):
        sys.executable = bundled
        multiprocessing.set_executable(bundled)
        return
    venv_python = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "python"
    if venv_python.exists():
        sys.executable = str(venv_python)
        multiprocessing.set_executable(str(venv_python))


def main():
    global _APP
    config.migrate_from_sayo()
    _lock = _single_instance_or_exit()  # noqa: F841
    if not config.MAS and LOGIN_AGENT.exists():
        set_launch_at_login(True)  # rewrite: it may still point at the old Sayo.app
    _use_real_python_for_children()
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    _APP = Sayo(background="--background" in sys.argv)
    _APP.run()


if __name__ == "__main__":
    main()
