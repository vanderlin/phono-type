# Phono Type

(Formerly Sayo. The code, the `sayo` Python package and the repo keep the old name.)

Local voice dictation for macOS. Hold a key, talk, let go, and polished text appears wherever your cursor is, in any app.

By default everything runs on your Mac (Apple Silicon, MLX): no audio or text leaves the machine, and there is no account or subscription. If you want, you can switch the cleanup step to Apple Intelligence (also on-device) or to a cloud model (Claude or OpenAI, with your own API key).

## How it works

| You do | Phono Type does |
|---|---|
| **Hold `fn`**, speak, release | Transcribes, cleans up, and inserts the text at the cursor |
| Hold `fn`, tap **Space** | Locks into hands-free mode; press `fn` again to finish |
| **Double-tap `fn`** | Hands-free mode too |
| Hold **`fn` + `Control`** | **Command Mode**: with text selected, speak an edit ("make this friendlier", "translate to Spanish", "turn into bullets"); with nothing selected, speak a request ("write a short thank-you to Sam") |
| **Esc** while recording | Cancel |

All shortcuts can be changed in the dashboard (Settings › Shortcuts): click a shortcut and press the new key or key combination.

The pipeline:

1. **Speech to text**: Whisper large-v3-turbo (MLX) by default. It supports 100+ languages and detects the language automatically. Quiet speech is boosted, and silence is dropped so Whisper doesn't make up text. Parakeet and Apple's on-device recognizer are alternatives.
2. **Cleanup**: Qwen3.5 4B (MLX) by default. It removes ums and stutters, keeps only your corrected version ("Tuesday, no, Wednesday"), turns spoken "new paragraph" or "comma" into formatting, makes lists and fixes punctuation. It never answers or rewrites what you said; a check falls back to the raw transcript if it tries.
3. **Writing style depends on the app** you're in: casual in Slack and Messages, formal in Mail, exact technical terms in code editors and terminals.
4. **Dictionary and replacements** spell names and jargon the way you want.
5. **Snippets**: say "my calendar link" and the full text is inserted.
6. **Insertion** pastes the text, then puts back whatever was on your clipboard.

A small pill at the bottom of the screen shows a live waveform while you talk and dots while it works.

## Dashboard

Click the menu bar icon › **Open Phono Type** (or open the app from the Dock or Spotlight).

- **Home**: words dictated, speaking speed, time saved, streak, a 30-day chart and your top apps
- **History**: every dictation, searchable, with copy, view-original and delete
- **Dictionary**: words to spell your way, and replacements
- **Snippets**: phrases that expand to longer text
- **Style**: the tone for each kind of app, and what each tone means
- **Settings**: shortcuts, microphone, language, models, sounds, launch at login and privacy

Everything is stored in a small SQLite database at `~/Library/Application Support/Phono Type/sayo.db`. Data from before the rename (`…/Application Support/Sayo`) is moved there on first launch.

## Install

Requires an Apple Silicon Mac, [uv](https://docs.astral.sh/uv/), and the Xcode command line tools (`xcode-select --install`).

```bash
git clone https://github.com/vanderlin/phono-type.git ~/sayo
cd ~/sayo
uv sync --python 3.12
./packaging/build_app.sh     # creates ~/Applications/Phono Type.app
open "$HOME/Applications/Phono Type.app"
```

The first launch downloads the default models, about 5 GB, into `~/Library/Application Support/Phono Type/models`.

Then grant **Phono Type** two permissions in System Settings › Privacy & Security:

- **Accessibility**: needed to watch the shortcut and to paste. Phono Type asks for it.
- **Microphone**: macOS asks the first time you dictate.

The app is signed ad hoc, so after a rebuild macOS may ask for Accessibility again. If the shortcut stops working, remove Phono Type from the Accessibility list and add it back.

Stop `fn` from opening the emoji picker: System Settings › Keyboard › "Press 🌐 key to" → **Do Nothing**.

To start Phono Type at login, turn on **Launch at login** in Settings.

The app bundle runs Python from this folder's `.venv`, so keep the folder where it is after building.

## Engines

Pick them in Settings › Models. Local models download when you choose them; switching between two local models deletes the old one (turn off **Delete old models** to keep both).

**Speech**

| Engine | Runs | Notes |
|---|---|---|
| Whisper large-v3 turbo (default) | This Mac, about 2 GB memory | 99 languages, uses your dictionary |
| Whisper small (English), Whisper large-v3 | This Mac | smaller and faster, or slower and slightly more accurate |
| Parakeet v3 | This Mac, about 2 GB memory | very fast; 25 European languages; ignores the dictionary |
| Apple on-device | Built into macOS | no download; first use of a language fetches Apple's model |

**Cleanup and Command Mode**

| Engine | Runs | Notes |
|---|---|---|
| Qwen3.5 4B (default) | This Mac, about 4 GB memory | best of the light local models in our tests |
| Qwen3 4B, Gemma 4 E4B, Qwen3 8B, Qwen3 30B | This Mac | from lighter to best quality (30B holds about 18 GB) |
| Apple Intelligence | Built into macOS | needs Apple Intelligence turned on |
| Claude Haiku / Sonnet / Opus 5.5 | Anthropic's API | needs an Anthropic API key |
| OpenAI | OpenAI's API | needs an OpenAI API key; you choose the model (default `gpt-5-mini`) |

Cloud engines receive only the transcript, never audio. API keys are stored in the macOS Keychain, and API usage is billed to your API account, separately from a Claude or ChatGPT subscription. If a cloud call fails (offline, bad key), Phono Type still types a basic tidy of the transcript.

Apple's engines run through a small Swift helper (`packaging/sayo_apple.swift`) that the app compiles on first use (the App Store build ships it precompiled).

**Free memory when idle** (Settings › Memory) unloads local models after a few minutes without dictation.

Turn off **AI cleanup** to type exactly what was heard.

## Development

```bash
uv run sayo                          # run from a terminal (permissions then go to your terminal app)
uv run pytest                        # fast tests: cleanup guard, fallback tidy, snippets, model files
uv run python tests/engine_test.py   # synthesize speech with `say` and run the whole pipeline (needs ffmpeg)
```

Logs: `~/Library/Logs/Phono Type/sayo.log`.

| File | What it does |
|---|---|
| `sayo/app.py` | Menu bar app, dictation flow, dashboard API |
| `sayo/engine.py` | Speech and cleanup engines (local, Apple, cloud) |
| `sayo/models.py` | Model catalog, downloads and deletion |
| `sayo/apple.py`, `packaging/sayo_apple.swift` | Apple speech and Apple Intelligence helper |
| `sayo/keys.py` | API keys in the Keychain |
| `sayo/hotkey.py` | Global shortcuts (Quartz event tap) |
| `sayo/audio.py` | Microphone capture |
| `sayo/system.py` | Frontmost app, selected text, pasting |
| `sayo/overlay.py` | The floating pill |
| `sayo/dashboard.py`, `sayo/ui/index.html` | The dashboard window |
| `sayo/store.py` | SQLite history, dictionary, snippets and settings |
| `sayo/brand.py` | The icon, drawn in code |
| `packaging/` | App bundle build and native launcher |

### Mac App Store build

`packaging/build_mas.sh` builds a self-contained, sandboxed `Phono Type.app` (Python and all
packages inside the bundle) for the Mac App Store. That edition uses Input Monitoring
instead of Accessibility and can fall back to copy-only insertion. See
[docs/app-store.md](docs/app-store.md) for what differs and what's left to do.
