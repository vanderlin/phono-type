# Phono Type in Swift: plan

Goal: a native Swift build the user can run daily instead of the Python one, with the same
data (`~/Library/Application Support/Phono Type/sayo.db`, same schema) and the same model
files on disk. The Python app stays in place until the Swift one matches it.

## Library choices

| Part | Choice | Why |
|---|---|---|
| Speech | Own Whisper port on **MLX Swift** (`swift/Sources/PhonoType/Whisper`) | Reads the exact `mlx-community/whisper-*` folders the Python app already downloaded (`weights.npz` / `.safetensors`), so nothing re-downloads and both apps share one models folder. WhisperKit would need separate Core ML models and an ANE compile on first load. mlx-audio-swift has a Whisper, but it pulls in 30 other models and zstd, and needs safetensors plus tokenizer files the mlx-community repos don't have. |
| Cleanup and Command Mode | **mlx-swift-lm** 3.33 (`MLXLLM`, `qwen3_5` supported) with swift-transformers tokenizers | Same weights (`mlx-community/Qwen3.5-4B-MLX-4bit`), same chat template, `enable_thinking=false`. |
| Apple engines | `Speech` (SpeechAnalyzer) and `FoundationModels`, in-process | No helper process to compile or ship. |
| Cloud engines | `URLSession` against the Anthropic and OpenAI HTTP APIs | No SDKs. Keys stay in the Keychain under the same service ("Phono Type"). |
| UI | AppKit: `NSStatusItem` menu, a borderless `NSPanel` pill, and the existing dashboard (`sayo/ui/index.html`) in a `WKWebView` with the same JSON bridge | The dashboard is 46 KB of finished HTML/JS; reimplementing its `api_*` methods in Swift gives parity without redrawing it. It can move to SwiftUI later, screen by screen. |
| Storage | system `SQLite3` | Same schema and JSON-encoded settings as `sayo/store.py`. |
| Hotkey | `CGEventTap`, same state machine as `sayo/hotkey.py` | |
| Audio | `AVAudioEngine` input tap, resampled to 16 kHz mono | |
| Downloads | `URLSession` writing the Hugging Face cache layout (`models--org--name/{blobs,snapshots,refs}`) | Python and Swift see the same files. |
| Build | SwiftPM package built with `xcodebuild` (MLX needs its Metal library), assembled into an `.app` by `swift/build_app.sh` | No Xcode project to maintain. |

## Order

1. Vertical slice: hold the shortcut, record, Whisper, Qwen cleanup, paste into the frontmost app, the pill shows state.
2. Parity: menu bar, dashboard (history, stats, dictionary, replacements, snippets, styles, settings, shortcuts), model management and downloads, idle unload, retry last dictation, launch at login, permission onboarding.
3. Later: Parakeet (no MLX Swift port here yet), a MAS build of the Swift app.

## Bundle ids

- Dev build: `local.sayo.dictation` (same as the Python app; they share data and `app.lock`, so only one runs at a time).
- App Store build: `com.vanderlin.sayo`.
