# Sayo

Local voice dictation for macOS. Hold a key, talk, let go, and polished text appears wherever your cursor is, in any app.

Everything runs on your Mac (Apple Silicon, MLX). No audio or text leaves the machine, and there is no account, subscription or network service.

## How it works

| You do | Sayo does |
|---|---|
| **Hold `fn`**, speak, release | Transcribes, cleans up, and inserts the text at the cursor |
| Hold `fn`, tap **Space** | Locks into hands-free mode; press `fn` again to finish |
| **Double-tap `fn`** | Hands-free mode too |
| Hold **`fn` + `Control`** | **Command Mode**: with text selected, speak an edit ("make this friendlier", "translate to Spanish", "turn into bullets"); with nothing selected, speak a request ("write a short thank-you to Sam") |
| **Esc** while recording | Cancel |

All shortcuts can be changed in the dashboard (Settings › Shortcuts): click a shortcut and press the new key or key combination.

The pipeline:

1. **Whisper large-v3-turbo** (MLX) for speech to text. It supports 100+ languages and detects the language automatically. Quiet speech is boosted, and silence is dropped so Whisper doesn't make up text.
2. **Qwen3 instruct** (MLX) for cleanup. It removes ums and stutters, keeps only your corrected version ("Tuesday, no, Wednesday"), turns spoken "new paragraph" or "comma" into formatting, makes lists and fixes punctuation. It never answers or rewrites what you said; a check falls back to the raw transcript if it tries.
3. **Writing style depends on the app** you're in: casual in Slack and Messages, formal in Mail, exact technical terms in code editors and terminals.
4. **Dictionary and replacements** spell names and jargon the way you want.
5. **Snippets**: say "my calendar link" and the full text is inserted.
6. **Insertion** pastes the text, then puts back whatever was on your clipboard.

A small pill at the bottom of the screen shows a live waveform while you talk and dots while it works.

## Dashboard

Click the menu bar icon › **Open Sayo** (or open the app from the Dock or Spotlight).

- **Home**: words dictated, speaking speed, time saved, streak, a 30-day chart and your top apps
- **History**: every dictation, searchable, with copy, view-original and delete
- **Dictionary**: words to spell your way, and replacements
- **Snippets**: phrases that expand to longer text
- **Style**: the tone for each kind of app, and what each tone means
- **Settings**: shortcuts, microphone, language, models, sounds, launch at login and privacy

Everything is stored in a small SQLite database at `~/Library/Application Support/Sayo/sayo.db`.

## Install

Requires an Apple Silicon Mac, [uv](https://docs.astral.sh/uv/), and the Xcode command line tools (`xcode-select --install`).

```bash
git clone https://github.com/vanderlin/sayo.git ~/sayo
cd ~/sayo
uv sync --python 3.12
./packaging/build_app.sh     # creates ~/Applications/Sayo.app
open ~/Applications/Sayo.app
```

The first launch downloads the models, about 19 GB, into `~/.cache/huggingface`.

Then grant **Sayo** two permissions in System Settings › Privacy & Security:

- **Accessibility**: needed to watch the shortcut and to paste. Sayo asks for it.
- **Microphone**: macOS asks the first time you dictate.

The app is signed ad hoc, so after a rebuild macOS may ask for Accessibility again. If the shortcut stops working, remove Sayo from the Accessibility list and add it back.

Stop `fn` from opening the emoji picker: System Settings › Keyboard › "Press 🌐 key to" → **Do Nothing**.

To start Sayo at login, turn on **Launch at login** in Settings.

The app bundle runs Python from this folder's `.venv`, so keep the folder where it is after building.

## Models

| Setting | Default | Notes |
|---|---|---|
| Speech | `mlx-community/whisper-large-v3-turbo` | about 1.6 GB, about 0.3 s per dictation |
| Cleanup | `mlx-community/Qwen3-30B-A3B-Instruct-2507-4bit` | best quality, about 17 GB RAM, 0.2–0.9 s |
| Cleanup (light) | `mlx-community/Qwen3-4B-Instruct-2507-4bit` | about 2.5 GB, for Macs with less memory; rewords a little more |

Turn off **AI cleanup** to type exactly what Whisper heard.

## Development

```bash
uv run sayo                          # run from a terminal (permissions then go to your terminal app)
uv run python tests/engine_test.py   # synthesize speech with `say` and run the whole pipeline
```

Logs: `~/Library/Logs/Sayo/sayo.log`.

| File | What it does |
|---|---|
| `sayo/app.py` | Menu bar app, dictation flow, dashboard API |
| `sayo/engine.py` | Whisper and the cleanup / command model |
| `sayo/hotkey.py` | Global shortcuts (Quartz event tap) |
| `sayo/audio.py` | Microphone capture |
| `sayo/system.py` | Frontmost app, selected text, pasting |
| `sayo/overlay.py` | The floating pill |
| `sayo/dashboard.py`, `sayo/ui/index.html` | The dashboard window |
| `sayo/store.py` | SQLite history, dictionary, snippets and settings |
| `sayo/brand.py` | The icon, drawn in code |
| `packaging/` | App bundle build and native launcher |

### Mac App Store build

`packaging/build_mas.sh` builds a self-contained, sandboxed `Sayo.app` (Python and all
packages inside the bundle) for the Mac App Store. That edition uses Input Monitoring
instead of Accessibility and can fall back to copy-only insertion. See
[docs/app-store.md](docs/app-store.md) for what differs and what's left to do.
