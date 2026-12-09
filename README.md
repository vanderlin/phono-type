# Phono Type

A native Swift app for Apple Silicon Macs. (Formerly Sayo: some file names, such as the database `sayo.db`, keep the old name.)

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

1. **Speech to text**: Whisper large-v3-turbo (MLX) by default. It supports 100+ languages and detects the language automatically. Quiet speech is boosted, and silence is dropped so Whisper doesn't make up text. Apple's on-device recognizer is an alternative.
2. **Cleanup**: Qwen3.5 4B (MLX) by default. It removes ums and stutters, keeps only your corrected version ("Tuesday, no, Wednesday"), turns spoken "new paragraph" or "comma" into formatting, makes lists and fixes punctuation. It never answers or rewrites what you said; a check falls back to the raw transcript if it tries.
3. **Writing style depends on the app** you're in: casual in Slack and Messages, formal in Mail, exact technical terms in code editors and terminals.
4. **Dictionary and replacements** spell names and jargon the way you want.
5. **Snippets**: say "my calendar link" and the full text is inserted.
6. **Insertion** pastes the text, then puts back whatever was on your clipboard.

A small pill at the bottom of the screen shows a live waveform while you talk and a moving bead while it works. Click the pill to start or stop hands-free dictation. Drag it to any side of the screen, where it snaps into place (upright on the left and right); hold Shift while dragging to put it anywhere.

## Dashboard

Click the menu bar icon › **Open Phono Type** (or open the app from the Dock or Spotlight).

- **Home**: words dictated, speaking speed, time saved, streak, a 30-day chart and your top apps
- **History**: every dictation, searchable, with copy, view-original and delete
- **Dictionary**: words to spell your way, and replacements
- **Snippets**: phrases that expand to longer text
- **Style**: the tone for each kind of app, and what each tone means
- **Settings**: shortcuts, microphone, language, models, sounds, launch at login and privacy

Everything is stored in a small SQLite database at `~/Library/Application Support/Phono Type/sayo.db`. 

## Install

Phono Type isn't on the App Store yet, so you build it from source. It takes a few minutes.

**You need**

- A Mac with Apple Silicon (M1 or later) running **macOS 26** or later
- **Xcode 26** or later (the full app from the App Store, not just the command line tools; MLX needs its Metal compiler)
- About 5 GB of free disk space for the default models

**Build and install**

```bash
git clone https://github.com/vanderlin/phono-type.git
cd phono-type
INSTALL=1 swift/build_app.sh
open "$HOME/Applications/Phono Type.app"
```

`build_app.sh` compiles the app with `xcodebuild` (the first build fetches the Swift packages and takes a while) and puts it in `swift/build/`. `INSTALL=1` also copies it to `~/Applications/Phono Type.app`. If an older Phono Type is already there, it is kept as `Phono Type (Python).app`; you can delete it.

If the build stops with a missing Metal toolchain, install it and run the script again:

```bash
xcodebuild -downloadComponent MetalToolchain
```

**First launch**

1. The default models download, about 5 GB, into `~/Library/Application Support/Phono Type/models`. The menu bar icon shows progress.
2. Grant two permissions in System Settings › Privacy & Security:
   - **Accessibility**: to watch the shortcut and paste the text. Phono Type asks for it.
   - **Microphone**: macOS asks the first time you dictate.
3. Stop `fn` from opening the emoji picker: System Settings › Keyboard › "Press 🌐 key to" → **Do Nothing**.
4. Hold `fn`, say something, and let go.

To start Phono Type at login, turn on **Launch at login** in Settings.

The app is signed ad hoc on your Mac, so after every rebuild macOS forgets the Accessibility permission. If the shortcut stops working, remove Phono Type from the Accessibility list and add it back, or run:

```bash
tccutil reset Accessibility local.sayo.dictation
```

then reopen the app and grant it again.

**Update**

```bash
git pull
INSTALL=1 swift/build_app.sh
```

Then quit Phono Type from the menu bar, reopen it, and grant Accessibility again.

**Uninstall**

Quit the app, delete `~/Applications/Phono Type.app`, and if you want your history and models gone too, delete `~/Library/Application Support/Phono Type`.

## Engines

Pick them in Settings › Models. Local models download when you choose them; switching between two local models deletes the old one (turn off **Delete old models** to keep both).

**Speech**

| Engine | Runs | Notes |
|---|---|---|
| Whisper large-v3 turbo (default) | This Mac, about 2 GB memory | 99 languages, uses your dictionary |
| Whisper small (English), Whisper large-v3 | This Mac | smaller and faster, or slower and slightly more accurate |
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

**Free memory when idle** (Settings › Memory) unloads local models after a few minutes without dictation.

Turn off **AI cleanup** to type exactly what was heard.

## Development

The app lives in `swift/`, a Swift package built with `xcodebuild` (see `swift/build_app.sh`).

```bash
swift/build_app.sh                                   # build only, into swift/build/
INSTALL=1 swift/build_app.sh                         # build and install to ~/Applications
"swift/build/Phono Type.app/Contents/MacOS/PhonoType" --pipeline clip.wav   # transcribe + clean up a file, with timings
PHONO_APP_DIR=/tmp/phono-test "swift/build/Phono Type.app/Contents/MacOS/PhonoType"  # run against a separate data folder
```

Logs: `~/Library/Logs/Phono Type/sayo.log`.

| File (in `swift/Sources/PhonoType/`) | What it does |
|---|---|
| `AppMain.swift`, `AppState.swift` | Menu bar app, dictation flow, settings, launch at login |
| `Engine.swift` | Speech and cleanup engines (MLX, Apple, Claude, OpenAI) |
| `Whisper/` | Whisper on MLX Swift: audio features, model, tokenizer, decoding |
| `Models.swift` | Model catalog, downloads and deletion |
| `TextRules.swift` | Prompts, styles, the cleanup guard, fallback tidy, snippets |
| `Hotkey.swift` | Global shortcuts (event tap) |
| `Audio.swift` | Microphone capture |
| `SystemGlue.swift` | Frontmost app, selected text, pasting |
| `Overlay.swift` | The floating pill |
| `Dashboard.swift`, `API.swift` | The dashboard window and its bridge (the page itself is `sayo/ui/index.html`) |
| `Store.swift` | SQLite history, dictionary, snippets and settings |
| `Keys.swift` | API keys in the Keychain |
| `Brand.swift` | The icon, drawn in code |

### The earlier Python version

Phono Type started as a Python app (the `sayo/` package, `packaging/`, `tests/`). It is retired, but still in the repo: the Swift build uses its dashboard page (`sayo/ui/index.html`), and the Python tests describe the text rules the Swift code follows. The Mac App Store notes in [docs/app-store.md](docs/app-store.md) were written for the Python build. [docs/swift-plan.md](docs/swift-plan.md) explains the move to Swift.
