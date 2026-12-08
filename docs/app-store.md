# Shipping Sayo on the Mac App Store

Status: feasibility study and engineering prep, December 2026.
Branch: `claude/app-store-d51a6f`.

## Verdict: go, with a reduced App Store edition

A Mac App Store (MAS) version of Sayo is possible, but it can't be the same app as the
direct download. The sandbox and App Review rule out three things Sayo does today:

1. **Swallowing keys.** The hotkey tap can listen to keys but not consume them. Hold-fn and
   fn+Control still work. Esc-to-cancel still cancels, but the Esc also reaches the
   frontmost app. "Tap Space while holding to lock" would type a space, so the MAS edition
   drops it; double-tap fn still locks hands-free.
2. **The Accessibility API.** Sayo can't read the selection through `AXUIElement`, and it
   must not even call `AXIsProcessTrusted`. Command Mode reads the selection by sending
   ⌘C and reading the clipboard instead, which Sayo already does as a fallback.
3. **The 19 GB first-run download.** The default models have to be much smaller (about
   2.5 GB) for review and for most users. The 30B model can stay as an option.

Auto-paste (posting ⌘V) is technically allowed in the sandbox, but App Review is where the
risk is. Plan for a clipboard-only fallback that ships if review rejects auto-paste.

The biggest open risk is not the sandbox. It is App Review's reading of guideline 2.4.5 on
synthetic keystrokes. Second is how a Python app with about 900 MB of native code and
pyobjc fares in review. Neither can be settled without a TestFlight build and a review
submission, and both need the Apple Developer account.

**Recommendation:** keep the direct download (Developer ID + notarization) as the main way
to get Sayo. It is the full-featured edition and takes a fraction of the work. Ship the MAS
edition as a second, slightly reduced build from the same code. Several local-dictation
apps already do exactly this split, such as Wavetype, whose MAS edition is clipboard-paste
only.

---

## 1. Global hold-to-talk key

| Approach | Sandbox | Permission | Can it consume keys? | Verdict |
|---|---|---|---|---|
| `CGEventTap` with `kCGEventTapOptionDefault` (today) | Needs the **PostEvent** privilege. On macOS 27.3 this falls under "System & App Protection Override", with several warnings and no prompt ([forum 860768](https://developer.apple.com/forums/thread/860768)) | Accessibility / Override | Yes | Not suitable for MAS |
| `CGEventTap` with `kCGEventTapOptionListenOnly` | **Allowed.** Apple DTS: the ListenEvent and PostEvent privileges are compatible with the App Sandbox; the Accessibility one is not ([forum 820594](https://developer.apple.com/forums/thread/820594), [780626](https://developer.apple.com/forums/thread/780626), [789896](https://developer.apple.com/forums/thread/789896)) | **Input Monitoring** (`CGPreflightListenEventAccess` / `CGRequestListenEventAccess`) | No | **Use this** |
| `NSEvent.addGlobalMonitorForEvents` | Works ([forum 811443](https://developer.apple.com/forums/thread/811443)) | Same Input Monitoring grant | No | Same limits, and fn-key handling is less precise. No benefit. |
| `RegisterEventHotKey` (Carbon) | Allowed, no permission | none | n/a | Fires on key-down only, can't detect a modifier held on its own (fn). Fine for a toggle shortcut, can't do hold-fn. |

Known wrinkle: developers report that `CGRequestListenEventAccess` doesn't always add the
app to the Input Monitoring list ([forum 828052](https://developer.apple.com/forums/thread/828052)).
Sayo already has a "click to fix" status that opens the pane. In the MAS edition it should
call `CGRequestListenEventAccess()` first, then open `Privacy_ListenEvent`.

**What changes in Sayo** (`sayo/hotkey.py`, done on this branch): a `listen_only` mode.
In it, the tap is created listen-only, every `return None` (swallow) becomes a no-op, and
"Space to lock" is turned off. Modifier-only shortcuts (fn, fn+⌃, right ⌥ …) are
unaffected. A plain-key shortcut (e.g. F5) still works, but the key also reaches the
frontmost app, so the dashboard should steer MAS users toward modifier shortcuts.

## 2. Inserting text into other apps

| Piece | Today | In the sandbox |
|---|---|---|
| Write the clipboard | `NSPasteboard` | Allowed |
| Post ⌘V | `CGEventPost(kCGHIDEventTap, …)`, Accessibility | **Technically allowed** with the PostEvent privilege (`CGPreflightPostEventAccess` / `CGRequestPostEventAccess`), shown in System Settings under Accessibility. **App Review risk:** a clipboard manager was rejected under 2.4.5 ("Accessibility features should not be used for non-accessibility purposes") for exactly this ([forum 820594](https://developer.apple.com/forums/thread/820594)). Another was rejected because it checked the grant with `AXIsProcessTrusted`; its fix was to use only the PostEvent calls ([Clipbara PR #101](https://github.com/mobrava/Clipbara/pull/101)). |
| Read the selection (Command Mode) | `AXUIElementCopyAttributeValue(kAXSelectedTextAttribute)` | **Not allowed.** DTS: "the APIs gated by the Accessibility privilege are not compatible with the App Sandbox". Use the existing ⌘C fallback (PostEvent) only. |
| Frontmost app name and bundle id | `NSWorkspace` | Allowed |

Shipping MAS apps that do post a paste keystroke, so it does pass review at least
sometimes:

- **Voice Type: Offline Dictation** ([App Store](https://apps.apple.com/app/id6736525125)):
  local Whisper and other models, downloaded after install, "hold to talk, release to
  insert", asks for Microphone and Accessibility.
- **HoldToTalk Voice Dictation** ([App Store](https://apps.apple.com/app/id6787037781)):
  pastes into the focused app using "a limited paste-keystroke privilege shown under
  Accessibility". Its hotkey is a toggle registered without Input Monitoring. It uses
  hosted transcription.
- **Wavetype**: local Whisper; its MAS edition is sandboxed and **clipboard-paste only**,
  while the direct edition auto-pastes.

**Design for the MAS edition** (done on this branch, behind `config.MAS`):

1. Never call `AXIsProcessTrusted*` or any `AXUIElement*` API.
2. Auto-paste is a setting ("Paste automatically"). When it is on, Sayo uses
   `CGPreflightPostEventAccess` / `CGRequestPostEventAccess` and posts ⌘V.
3. When it is off, or the privilege is missing, Sayo copies the text, shows "Copied —
   press ⌘V" on the pill and in a notification, and doesn't restore the old clipboard.
4. In the review notes, explain that the only synthetic event is one ⌘V (and ⌘C in
   Command Mode) right after the user releases their own dictation shortcut, and
   include a short screen recording. If review still rejects it, flip the default to
   clipboard-only and resubmit; no code change is needed.

## 3. Packaging a self-contained bundle

What the MAS needs: everything inside the .app, every Mach-O signed with your
"Apple Distribution" certificate, the main executable signed with the sandbox entitlement,
any helper executable signed with `app-sandbox` + `inherit`, a provisioning profile embedded
as `Contents/embedded.provisionprofile`, and a `.pkg` signed with "Mac Installer
Distribution". No code may be downloaded at runtime. The bundle can't be written to, so no
`.pyc` writes. The hardened runtime isn't required for the MAS (it is for notarized
Developer ID builds). It is off by default here because of numba, as explained below.

| Option | Fit for Sayo |
|---|---|
| **py2app** | Knows pyobjc well and has shipped MAS apps. It expects a framework Python, but uv installs python-build-standalone, which isn't one. It also needs recipes for mlx's `.metallib`, `tokenizers` and `hf_xet`, and gives no help with sandbox helpers or signing order. |
| **Briefcase** | Uses its own Python support package and signs everything, and is aimed at notarized Developer ID builds. You'd have to restructure the project (`pyproject` `[tool.briefcase]`, its own app template and launcher). The fork-bomb safeguards would need porting into its stub. |
| **PyInstaller** | Its onedir `.app` can be signed. But it freezes into an archive with its own bootloader, and multiprocessing needs `freeze_support()`. Its sandbox and MAS story is the weakest of the three. |
| **Hand-built (chosen)** | Reuses `packaging/launcher.c` and all three safeguards. It copies the uv Python home and the venv's site-packages into `Contents/Resources`, rewrites the libpython install name to `@rpath`, precompiles `.pyc` (unchecked-hash, so
they never need rewriting) and signs inside-out. About 150 lines of shell, and nothing is hidden. |

Layout produced by `packaging/build_mas.sh`:

```
Sayo.app/Contents/
  MacOS/Sayo                  launcher, built with -DBUNDLED (finds Python relative to itself)
  Helpers/sayo-python         same launcher in interpreter-only mode (sys.executable for children)
  Frameworks/libpython3.12.dylib
  Resources/python/lib/python3.12/...        stdlib + lib-dynload
  Resources/python/lib/python3.12/site-packages/...   mlx, mlx_lm, mlx_whisper, numpy, ...
  Resources/app/sayo/...                     the app's own code + ui/
  Resources/Sayo.icns
  Info.plist, embedded.provisionprofile (added by you)
```

Fork-bomb safeguards in the bundle:

1. **Interpreter-mode argv passthrough.** Kept in `launcher.c` for both binaries.
2. **`sys.executable` points to a real Python.** In the bundle that is
   `Contents/Helpers/sayo-python`, which only ever runs as an interpreter. It is signed
   with `app-sandbox` + `inherit` so children stay in Sayo's sandbox.
3. **Single-instance flock.** Unchanged, in `sayo/app.py`. The lock file is in the
   container's Application Support.

**Trimming:** about 1.2 GB of site-packages today. `torch` (570 MB) and `sympy` and
`networkx` (which come with it) are only pulled in by `transformers`/`scipy` when present,
and Sayo's code path doesn't need them. The script drops them by default (`KEEP_TORCH=1`
keeps them). Verified: the sandboxed bundle transcribes and runs the LLM with torch
absent (see §8). It also drops `pip`, `setuptools`, tests and headers. Result: 742 MB.

**MLX, Metal and numba in the sandbox:** Metal is available to sandboxed apps; Draw Things
and other MAS apps run Metal ML. MLX compiles Metal shaders with `newLibraryWithSource`,
which is GPU code and needs no JIT entitlement. **numba does JIT CPU code**:
`sayo/engine.py` asks Whisper for `word_timestamps=True` (needed by
`hallucination_silence_threshold`), and `mlx_whisper.timing` compiles that with
numba/llvmlite. The App Sandbox alone allows that. The hardened runtime does not, unless
you add `com.apple.security.cs.allow-unsigned-executable-memory`. The hardened runtime
isn't required for the MAS, so `build_mas.sh` leaves it off by default. `HARDENED=1` turns
it on and adds that entitlement.

**App Review risks specific to Python:**

- Native code in `Contents/Resources` works and is what py2app does, but Apple's
  "Placing content in a bundle" prefers `Frameworks`/`MacOS`. If the uploader (Transporter)
  complains, move `lib-dynload` and the `.so` files into `Frameworks` and leave symlinks.
- The MAS static check for private API calls sometimes flags pyobjc or `ctypes` symbols.
  If it does, the rejection names the symbol, so it's fixable.
- The bundle will be about 600–700 MB without torch. That is fine (Xcode is 3+ GB).

## 4. Models

| | Today | MAS edition |
|---|---|---|
| Where | `~/.cache/huggingface` | Inside the container, `~/Library/Containers/<bundle id>/Data/Library/Application Support/Sayo/models` (`HF_HOME` set in `config.py`) |
| Default speech | whisper-large-v3-turbo (1.6 GB) | same |
| Default cleanup | Qwen3-30B-A3B 4-bit (~17 GB) | **Qwen3-4B-Instruct-2507 4-bit (~2.3 GB)**. 30B stays as an option in Settings with its size shown. |
| Total first-run download | ~19 GB | ~4 GB |
| Progress | status text only | status text with percent and GB on the pill and dashboard |
| Network entitlement | n/a | `com.apple.security.network.client` |

**Is downloading models allowed?** Guideline 2.5.2 bans downloading *code*. Apple DTS
has said updating ML models after install isn't in conflict with the guidelines, while
recommending that you confirm with App Review
([forum 793131](https://developer.apple.com/forums/thread/793131)). MLX weights are
`.safetensors`/`.npz` tensors plus JSON tokenizer files, which is data. Voice Type (above)
ships this way. Things to watch:

- **Only fetch weights.** `huggingface_hub` can fetch any file in a repo; restrict
  `allow_patterns` to `*.safetensors`, `*.json`, `*.txt`, `*.tiktoken`, `*.model`, and never
  `trust_remote_code` (the `mlx_lm` default is already off).
- **Guideline 4.2 / 2.1:** the reviewer must be able to use the app. Say in the review
  notes that the first launch downloads about 4 GB and roughly how long that takes, and
  make the dashboard show it clearly.
- **Hardware:** MLX needs Apple Silicon. Build arm64-only, set `LSMinimumSystemVersion`
  to 14.0, and set `LSRequiresNativeExecution`. The MAS shows "Requires a Mac with Apple
  silicon". Mention 16 GB RAM for the 30B option in the description.

**Later: Apple-hosted Background Assets** (macOS 26+). App Store-hosted asset packs
that download before first launch with system progress, no Hugging Face dependency, and
no network entitlement. It needs a Background Assets app extension, written in Swift,
in the bundle. That's worth doing after the first approval, not before.

## 5. Name

**Decided (2026-12-08): the App Store name is "Sayo Text".** The in-app name stays
"Sayo". The subtitle (30 characters, optional) is still open; candidates are
"Speak, it types" and "Private dictation". The App Store Connect record has **not** been
created yet; the work is on hold until you lift it. App Store Connect only confirms the
name is free when the record is created.

Background:

"Sayo" is already used by two voice apps on the App Store, and the obvious sayo domains
are taken. App Store Connect refuses a name already in use, and a similar name in the same
category invites a trademark complaint and confuses search. The name and subtitle are
reserved when you create the App Store Connect record, so **decide before creating it**:

- Keep "Sayo" as the brand with a distinguishing App Store name, e.g. "Sayo Dictation" or
  "Sayo — Local Dictation" (30-character limit). This is the cheapest option; check it is
  free in App Store Connect.
- Or rename now, before the MAS launch makes it permanent. The code's `APP_NAME` is one
  constant, but the user-visible strings, icon and container change with it.
- Either way: a domain you own for the privacy policy and support URL, and a quick
  USPTO/EUIPO trademark search on whatever you pick.

## 6. What only you can do

In order, with what to click:

1. **Enroll in the Apple Developer Program** ($99/year): developer.apple.com/programs →
   Enroll, as an individual or an organization. An organization needs a D-U-N-S number,
   and the seller name shown on the store is the legal name you enroll with.
2. **Pick the bundle id** and register it: developer.apple.com → Certificates, IDs &
   Profiles → Identifiers → + → App IDs → App. It must be a reverse-DNS name you control,
   e.g. `com.<yourdomain>.sayo` or `io.github.vanderlin.sayo`. It replaces
   `local.sayo.dictation`; pass it as `BUNDLE_ID=` to `build_mas.sh`. It can't be changed
   after the first upload.
3. **Certificates** (Certificates → +): "Apple Distribution" (signs the app) and
   "Mac Installer Distribution" (signs the .pkg). Add an "Apple Development" one for local
   sandbox testing. Easiest: Xcode → Settings → Accounts → Manage Certificates → +.
4. **Provisioning profiles** (Profiles → +): "Mac App Store Connect" for the bundle id,
   and "macOS App Development" with your Mac's UDID for testing. Download both.
5. **App Store Connect record**: appstoreconnect.apple.com → Apps → + → New App →
   macOS, with the name (see §5), primary language, bundle id and SKU.
6. **Agreements, Tax and Banking**: only needed for a paid app, and payouts depend on it.
7. **Privacy policy URL** (required) and **support URL**. Sayo's privacy story is simple:
   no data collected, everything on-device, a network connection only to download models
   from huggingface.co. Privacy "nutrition label": Data Not Collected.
8. **Screenshots**: at least one at 1280×800, 1440×900, 2560×1600 or 2880×1800. The
   dashboard and the pill over a real app are the obvious ones. Optional preview video.
9. **Pricing and availability**, age rating questionnaire, export compliance (Sayo uses
   only HTTPS for downloads, so it qualifies for the exemption; set
   `ITSAppUsesNonExemptEncryption` = NO, which the build script already does).
10. **Build, sign, upload, submit:** see §7. Upload with the Transporter app (free on
    the MAS) or `xcrun altool`/`notarytool`, test through TestFlight for Mac, then
    "Add for Review" with the review notes from §2 and §4.

Also worth doing in parallel, and good for the direct download either way: get a
"Developer ID Application" certificate and notarize the existing `build_app.sh` build so
anyone can download it from GitHub.

## 7. What's on this branch

- `packaging/Sayo-MAS.entitlements`: sandbox, microphone, outgoing network, user-selected
  read-only files (for importing an old database).
- `packaging/Sayo-helper.entitlements`: sandbox + inherit, for `Helpers/sayo-python`.
- `packaging/build_mas.sh`: builds `packaging/build/mas/Sayo.app` as a self-contained
  bundle. Signs it ad-hoc with the sandbox entitlements by default, so it can be tested
  locally. Set `BUNDLE_ID` (default `local.sayo.dictation.mas`, so it never shares a
  container or permission grants with the direct build) and `TEAM_ID`. With `SIGN_ID="Apple Distribution: …"`, `PROFILE=…` and
  `INSTALLER_ID="3rd Party Mac Developer Installer: …"` it signs for real and produces
  `Sayo.pkg` for upload.
- `packaging/launcher.c`: a `BUNDLED` build mode that finds Python relative to the
  executable, plus an interpreter-only mode for the helper. The non-MAS build is
  unchanged.
- `sayo/config.py`: `MAS` flag (set by the launcher via `SAYO_MAS=1`), container-safe
  paths, `HF_HOME` inside Application Support, smaller default LLM for MAS, bundle id from
  the environment.
- `sayo/hotkey.py`: `listen_only` mode.
- `sayo/system.py`: Input Monitoring and PostEvent checks, auto-paste vs clipboard-only,
  no AX calls in MAS mode.
- `sayo/app.py`: MAS permission flow, login item via `SMAppService` instead of a
  LaunchAgent plist, `NSWorkspace` instead of `open` subprocesses.
- `packaging/build_app.sh` (the direct build) still works as before.

## 8. Tested locally (ad-hoc signed, sandbox on)

The built bundle was run in its interpreter mode, which runs under the same sandbox and
container as the app (`HOME` became `~/Library/Containers/local.sayo.dictation.mas/Data`):

| Check | Result |
|---|---|
| Sandbox container, paths, `HF_HOME` inside Application Support | ✓ |
| MLX on the Metal GPU | ✓ |
| numba JIT (Whisper word timestamps), no hardened runtime | ✓ |
| `multiprocessing` spawn through `Helpers/sayo-python` (sandbox + inherit) | ✓ child ran, no stray processes |
| Download from huggingface.co (network.client) | ✓ |
| Whisper (tiny) + Qwen3 (0.6B) end to end via `sayo.engine`, torch absent | ✓ "Hello world, this is a test of the Dictation app." |
| **POSIX named semaphores** (`multiprocessing.Lock/Queue`) | ✗ `PermissionError`: the sandbox only allows semaphores named with an app-group prefix. Nothing in Sayo's path needs one today (tqdm catches the error and runs without its lock). If a future dependency does, add an `application-groups` entitlement and a `<TEAM_ID>.<group>` prefix. |

Not tested, because they need the GUI app, real certificates or a clean account: the
Input Monitoring and microphone prompts, auto-paste and copy-only mode, the login item,
and the 4 GB first-run download. The permission checks in the test above reported
"granted" only because a process launched from Terminal inherits Terminal's grants.

### Still to do before a first submission

- Build with your real certificates and profile, open it from Finder on a clean user
  account, and check: the Input Monitoring prompt, the microphone prompt, auto-paste,
  copy-only mode, the login item, and model download into the container.
- A model download progress UI with percent, and an `allow_patterns` filter on the
  Whisper download (`mlx_lm` already filters).
- The dashboard still says "Accessibility" for the paste permission; in the MAS edition
  it should say "Paste permission" and offer an Input Monitoring row.
- The login item (`SMAppService`) opens the app without `--background`, so it shows the
  dashboard at login. Detect a login launch, or remember "start hidden" as a setting.
- Interpreter mode relies on `PYTHONHOME`/`PYTHONPATH` environment variables, so a child
  started with `-I` or `-E` would fail to find the standard library. Nothing does that
  today; moving the paths into `PyConfig` in `launcher.c` would remove the risk.
- The App Store name decision (§5), privacy policy page, and screenshots.
- Optional: "Import from Sayo (direct download)" using an open panel pointed at
  `~/Library/Application Support/Sayo/sayo.db`, since the sandbox can't read it otherwise.

## 9. TestFlight setup (done 2026-12-08)

Under team 54HZN6M8HM:

- Certificates: **Apple Distribution** and **Mac Installer Distribution** (both expire
  2027-12-08). Their private keys are only in the login keychain. Export a backup from
  Keychain Access (My Certificates → right-click → Export) to somewhere safe.
- App ID **com.vanderlin.sayo** ("Sayo Mac").
- Profile **"Sayo macOS App Store"** (Mac App Store Connect, OSX), saved at
  `~/.sayo-signing/Sayo_macOS_App_Store.provisionprofile`. An iOS profile named
  "Sayo Mac App Store" was created by mistake first. It is unused and can be deleted in the
  portal.

Build, sign and upload in one command, once the App Store Connect record exists:

```bash
VENV=<repo>/.venv BUNDLE_ID=com.vanderlin.sayo TEAM_ID=54HZN6M8HM VERSION=0.2 BUILD_NUMBER=1 \
SIGN_ID="Apple Distribution: Todd Vanderlin (54HZN6M8HM)" \
INSTALLER_ID="3rd Party Mac Developer Installer: Todd Vanderlin (54HZN6M8HM)" \
PROFILE=$HOME/.sayo-signing/Sayo_macOS_App_Store.provisionprofile PROFILE_NAME="Sayo macOS App Store" \
UPLOAD=1 packaging/build_mas.sh
```

Raise `BUILD_NUMBER` for every upload. `DESTINATION=export` runs the same flow without
uploading. That flow was verified locally: Xcode re-signs and re-packages the archive and
keeps the helper's sandbox + inherit entitlements.

## 10. Before the first upload: merge main and recheck in the sandbox

Main has moved on since this branch: multiple engines (Parakeet, Apple SpeechAnalyzer and
Foundation Models through a Swift helper, Claude/OpenAI with keys in the Keychain), a
model manager (`sayo/models.py`, models in Application Support), and a Clean up button.
Merge main into this branch and recheck it under the sandbox. Points likely to matter
for the App Store edition:

- **Swift helper compiled at runtime.** This can't ship in the MAS build. Guideline 2.5.2
  forbids downloading or compiling code at runtime, the sandbox can't run `swiftc`, and
  users won't have the developer tools. Compile the helper at build time, put it in
  `Contents/Helpers`, and sign it with `Sayo-helper.entitlements` (sandbox + inherit).
  Alternatively, call SpeechAnalyzer and Foundation Models from the app's process.
- **Cloud engines (Claude/OpenAI).** These need `network.client`, which is already granted.
  But the privacy label becomes "data sent to a third party when you choose a cloud
  engine", the review notes must explain it, and the "everything stays on this Mac" text
  needs a qualifier. Keychain items work in the sandbox; the access group comes from the
  profile (`54HZN6M8HM.*`).
- **Model manager.** Models live in Application Support, which is already inside the
  container under the sandbox. Check that nothing still reads `~/.cache/huggingface` or
  absolute paths, and that downloads fetch weights only.
- **Parakeet.** Check its runtime: no torch (the bundle drops it), and no JIT or
  multiprocessing semaphores (§8).

## 11. First upload (2026-12-08)

- Name: **Phono Type** (App Store Connect app 6844702398, bundle id com.vanderlin.sayo, SKU phonotype).
  The bundle is `Phono Type.app` (executable `PhonoType`); menus, windows, notifications and the
  dashboard say Phono Type through `SAYO_DISPLAY_NAME`. The Python package, folders inside the
  container and the Keychain service keep the name Sayo.
- main merged (Parakeet, Apple engines, Claude/OpenAI, model manager). Checked in the sandbox:
  the Apple helper (speech and Apple Intelligence), Keychain read/write/delete through keyring,
  network to api.anthropic.com, parakeet/anthropic/openai imports, model downloads into the container.
- The Swift helper is compiled at build time into `Contents/Helpers/sayo-apple` (target macOS 26,
  signed sandbox + inherit); `sayo/apple.py` uses it when `SAYO_APPLE_HELPER` is set.
- Uploaded: version 1.0, build 202612081419, with
  `UPLOAD=1 BUNDLE_ID=com.vanderlin.sayo TEAM_ID=54HZN6M8HM PROFILE_NAME="Sayo macOS App Store" ... packaging/build_mas.sh`.
- Store text, privacy answers, review notes and screenshots: [app-store-listing.md](app-store-listing.md).
