"""App identity, paths and default settings. Settings themselves live in the database."""
import os
from pathlib import Path

APP_NAME = "Phono Type"  # what people see; also the folder names and the Keychain service
DISPLAY_NAME = APP_NAME
# The app was called Sayo until 2026-12; migrate_from_sayo() moves its data over once.
OLD_NAME = "Sayo"
# The launcher passes the real bundle id; local.sayo.dictation is the direct-download build.
BUNDLE_ID = os.environ.get("SAYO_BUNDLE_ID") or "local.sayo.dictation"

# Mac App Store edition: sandboxed, no Accessibility API, listen-only hotkey tap.
# Set by the MAS launcher (SAYO_MAS=1). Inside the sandbox Path.home() is the app's
# container (~/Library/Containers/<bundle id>/Data), so every path below lands there.
MAS = os.environ.get("SAYO_MAS") == "1"

APP_DIR = Path.home() / "Library" / "Application Support" / APP_NAME
LOG_DIR = Path.home() / "Library" / "Logs" / APP_NAME
# Models: the MAS edition keeps them in its container; the direct build keeps using the
# shared Hugging Face cache (~/.cache/huggingface) so existing downloads are reused.
MODELS_DIR = APP_DIR / "models"
if MAS:
    os.environ.setdefault("HF_HOME", str(MODELS_DIR))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
DB_PATH = APP_DIR / "sayo.db"
OLD_APP_DIR = Path.home() / "Library" / "Application Support" / OLD_NAME
LEGACY_DIR = Path.home() / "Library" / "Application Support" / "VTT"
# Database from when the app was called Utter; copied over on first launch as Sayo.
PREVIOUS_DB = Path.home() / "Library" / "Application Support" / "Utter" / "utter.db"

# Modifier flag bits (CGEventFlags) used by shortcuts.
CTRL = 0x40000

DEFAULTS = {
    # Shortcuts. type "modifier" = a modifier key pressed on its own (fn, right ⌥ …),
    # type "key" = a regular key, optionally with modifiers held. mods = required flags.
    "shortcuts": {
        "dictate": {"type": "modifier", "key": 63, "mods": 0},          # hold fn
        "command": {"type": "modifier", "key": 63, "mods": CTRL},       # hold fn + ⌃
        "hands_free": None,                                             # optional toggle key
    },
    "whisper_model": "mlx-community/whisper-large-v3-turbo",
    "llm_model": "mlx-community/Qwen3.5-4B-MLX-4bit",  # light; 30B is an option in Settings
    "language": None,  # None = auto-detect
    "ai_cleanup": True,
    "sounds": True,
    "show_idle_pill": True,
    "pill_position": None,       # None = bottom centre; see Overlay._frame
    "add_trailing_space": True,
    "restore_clipboard": True,
    # Post ⌘V after copying. Off = copy only and tell the user to paste (MAS fallback).
    "auto_paste": True,
    "min_hold_seconds": 0.25,
    "double_tap_seconds": 0.35,
    "input_device": None,
    "unload_after_minutes": 5,    # free model memory after this long unused; 0 = never
    "auto_delete_models": True,   # delete the previous model when switching
    "openai_model": "gpt-5-mini",  # used when the cleanup engine is OpenAI
    "typing_wpm": 40,  # baseline for "time saved"
    "styles": {
        "casual": [
            "com.tinyspeck.slackmacgap", "com.apple.MobileSMS", "com.hnc.Discord",
            "net.whatsapp.WhatsApp", "ru.keepcoder.Telegram", "com.facebook.archon",
        ],
        "formal": [
            "com.apple.mail", "com.microsoft.Outlook", "com.superhuman.electron",
            "com.microsoft.Word", "com.apple.iWork.Pages",
        ],
        "code": [
            "com.microsoft.VSCode", "com.todesktop.230313mzl4w4u92", "dev.zed.Zed",
            "com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable",
            "com.mitchellh.ghostty", "com.apple.dt.Xcode", "com.jetbrains.*",
            "com.anthropic.claudefordesktop",
        ],
    },
    "style_prompts": {
        "default": "Write clean, natural prose with correct punctuation.",
        "casual": "This is a chat message. Keep it conversational and light. "
                  "Do not add a trailing period to a single short sentence.",
        "formal": "This is an email or document. Use complete sentences, proper "
                  "capitalization and punctuation, and paragraph breaks where the topic shifts.",
        "code": "This is a developer tool. Preserve technical terms, file names, code "
                "identifiers (snake_case, camelCase, dotted.paths), flags and CLI commands "
                "exactly. Do not add markdown.",
    },
}

DEFAULT_SNIPPETS: dict[str, str] = {}
# Earlier versions seeded this example; it expanded inside ordinary sentences.
OLD_EXAMPLE_SNIPPET = ("my calendar link", "https://cal.example.com/me")


def style_for(cfg: dict, bundle_id: str | None) -> str:
    if not bundle_id:
        return "default"
    for style, ids in cfg.get("styles", {}).items():
        for pattern in ids:
            if pattern.endswith("*") and bundle_id.startswith(pattern[:-1]):
                return style
            if pattern == bundle_id:
                return style
    return "default"


def migrate_from_sayo() -> bool:
    """One-time move of ~/Library/Application Support/Sayo (database, models, settings) to
    the Phono Type folder: renames on the same disk, so it is instant and nothing
    re-downloads. Runs while the new folder has no database yet (something may already
    have created it empty). In the App Sandbox home is the app's container, so this only
    moves the container's own Sayo folder (left by earlier TestFlight builds), never the
    direct-download app's data. Skipped while an old Sayo copy is still running."""
    import fcntl
    import shutil

    if not OLD_APP_DIR.is_dir() or (APP_DIR / "sayo.db").exists():
        return False
    lock = OLD_APP_DIR / "app.lock"
    if lock.exists():
        fd = os.open(str(lock), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # held => Sayo is running
        except OSError:
            print("[sayo] Sayo is still running; not moving its data yet")
            return False
        finally:
            os.close(fd)
    if not APP_DIR.exists():
        APP_DIR.parent.mkdir(parents=True, exist_ok=True)
        OLD_APP_DIR.rename(APP_DIR)
    else:
        for item in OLD_APP_DIR.iterdir():
            dest = APP_DIR / item.name
            if dest.is_dir() and item.is_dir() and not any(dest.iterdir()):
                dest.rmdir()
            if not dest.exists():
                item.rename(dest)
        if not any(OLD_APP_DIR.iterdir()):
            OLD_APP_DIR.rmdir()
        else:
            shutil.move(str(OLD_APP_DIR), str(APP_DIR / "from-sayo"))  # leftovers, kept
    print(f"[sayo] moved {OLD_APP_DIR} to {APP_DIR}")
    return True
