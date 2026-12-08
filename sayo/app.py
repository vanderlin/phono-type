"""Sayo — local hold-to-talk dictation for macOS. Menu bar app + dashboard."""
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

from . import brand, config, system
from .audio import Recorder, is_silent, normalize
from .dashboard import Dashboard
from .engine import Engine, apply_snippets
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
WHISPER_MODELS = [["mlx-community/whisper-large-v3-turbo", "Whisper large-v3 turbo (recommended)"],
                  ["mlx-community/whisper-large-v3-mlx", "Whisper large-v3 (slower, slightly more accurate)"],
                  ["mlx-community/whisper-small.en-mlx", "Whisper small, English only (fastest)"]]
LLM_MODELS = [["mlx-community/Qwen3-30B-A3B-Instruct-2507-4bit", "Qwen3 30B (best, ~17 GB memory)"],
              ["mlx-community/Qwen3-4B-Instruct-2507-4bit", "Qwen3 4B (light, ~2.5 GB memory)"]]
# Plain keys that would break normal typing if used as a shortcut on their own.
UNSAFE_BARE_KEYS = set(range(0, 51)) | {36, 48, 49, 51, 53}

_APP = None


def on_main(fn, *args):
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
        super().__init__(config.APP_NAME, title=None, quit_button=None)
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

        self.status_item = rumps.MenuItem("Starting…")
        self.cleanup_item = rumps.MenuItem("AI Cleanup", callback=self.toggle_cleanup)
        self.cleanup_item.state = int(bool(self.cfg["ai_cleanup"]))
        self.recent_menu = rumps.MenuItem("Recent")
        self.menu = [
            rumps.MenuItem(f"Open {config.APP_NAME}", callback=lambda _: self.open_dashboard(),
                           key=","),
            self.status_item,
            None,
            self.cleanup_item,
            self.recent_menu,
            None,
            rumps.MenuItem(f"Quit {config.APP_NAME}", callback=lambda _: rumps.quit_application(),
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
        self.overlay = Overlay(self.recorder.levels, self.cfg.get("show_idle_pill", True))
        self._install_hotkey()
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
        new = self.store.build_cfg()
        self.cfg.clear()
        self.cfg.update(new)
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
                        "selection": None, "t0": time.monotonic()}
        self._sound("Tink")
        self.overlay.set_state("command" if command else ("locked" if locked else "listening"))
        threading.Thread(target=self._begin_capture, args=(self.session,), daemon=True).start()

    def _begin_capture(self, session):
        try:
            self.recorder.start()
        except Exception as e:  # noqa: BLE001
            print(f"[sayo] mic error: {e}")
            on_main(self._flash_error, "Microphone unavailable")
            return
        if session["command"]:
            session["selection"] = system.selected_text()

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
            threading.Thread(
                target=lambda: s.__setitem__("selection", system.selected_text()), daemon=True
            ).start()

    def on_stop(self):
        session, self.session = self.session, None
        self._sound("Pop")
        self.overlay.set_state("processing")

        def finish():
            audio = self.recorder.stop()
            self.jobs.put(("process", session, audio))

        threading.Thread(target=finish, daemon=True).start()

    def on_cancel(self, quiet=False):
        self.session = None
        if not quiet:
            self._sound("Funk")
        self.overlay.set_state("idle")
        threading.Thread(target=self.recorder.stop, daemon=True).start()

    # ------------------------------------------------------------- worker
    def _worker(self):
        while True:
            job = self.jobs.get()
            try:
                if job[0] == "load":
                    self.engine.ready = False
                    self.engine.load(status=lambda s: on_main(self._set_status, s, "busy"))
                    on_main(self._loaded)
                elif job[0] == "process":
                    self._process(job[1], job[2])
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                on_main(self._flash_error, f"Error: {e}")

    def _loaded(self):
        if self.hotkey is not None:
            self._set_ready()
        else:
            self._set_status("Models ready — waiting for permissions", "err")

    def _process(self, session, audio: np.ndarray):
        if session is None:
            return
        if len(audio) > 16000 * 0.5 and not np.any(audio):
            on_main(self._flash_error, "Mic is silent — allow Microphone access for Sayo")
            return
        if is_silent(audio):
            on_main(self._back_to_idle)
            return
        audio_s = len(audio) / 16000
        t0 = time.perf_counter()
        raw = self.engine.transcribe(normalize(audio))
        t1 = time.perf_counter()
        if not raw:
            on_main(self._back_to_idle)
            return

        style = None
        if session["command"]:
            text = self.engine.command(raw, session.get("selection"), session["app"])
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
            mode = "dictation"
            if self.cfg.get("add_trailing_space") and text and text[-1] in ".!?,:;":
                text += " "
        t2 = time.perf_counter()
        print(f"[sayo] {audio_s:.1f}s audio | whisper {(t1 - t0) * 1000:.0f} ms"
              f" | llm {(t2 - t1) * 1000:.0f} ms | {raw!r} -> {text!r}")

        if text.strip():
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
        rumps.notification(config.APP_NAME, "", "Copied — press ⌘V to paste", sound=False)

    def _after_dictation(self, row):
        self._rebuild_recent()
        self.dashboard.emit("dictation", row)

    # ------------------------------------------------------------------ UI
    def _back_to_idle(self):
        if self.hotkey is None or self.hotkey.state == IDLE:
            self.overlay.set_state("idle")

    def _flash_error(self, message):
        self._sound("Basso")
        print(f"[sayo] {message}")
        if self.hotkey:
            self.hotkey.reset()
        self.session = None
        self.overlay.set_state("error")
        rumps.notification(config.APP_NAME, "", message, sound=False)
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
            "ai_cleanup", "sounds", "show_idle_pill", "add_trailing_space", "restore_clipboard", "auto_paste",
            "input_device", "language", "whisper_model", "llm_model")}
        values["launch_at_login"] = launch_at_login_enabled()
        add = lambda opts, cur: opts if any(o[0] == cur for o in opts) else opts + [[cur, cur]]  # noqa: E731
        return {
            "values": values,
            "shortcuts": {k: ({"label": label(v)} if v else None) for k, v in self.cfg["shortcuts"].items()},
            "mics": mics,
            "languages": LANGUAGES,
            "whisper_models": add(WHISPER_MODELS, self.cfg["whisper_model"]),
            "llm_models": add(LLM_MODELS, self.cfg["llm_model"]),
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
        elif key in ("whisper_model", "llm_model") and value != old:
            self.jobs.put(("load",))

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
        """Ask macOS for the missing permission (its own prompt adds Sayo to the list) and
        open the matching System Settings page, with Sayo in front so it is easy to find."""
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
    _lock = _single_instance_or_exit()  # noqa: F841
    _use_real_python_for_children()
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    _APP = Sayo(background="--background" in sys.argv)
    _APP.run()


if __name__ == "__main__":
    main()
