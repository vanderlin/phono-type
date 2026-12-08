# Phono Type: App Store listing (draft)

Draft text for App Store Connect › Phono Type (Apple ID 6844702398) › macOS App › 1.0.
Entered into App Store Connect on 2026-12-08 except the screenshots (see the end of this file). Character limits are Apple's.

## App information

| Field | Draft |
|---|---|
| Name (30) | Phono Type |
| Subtitle (30) | Private dictation for your Mac |
| Primary category | Productivity |
| Secondary category | Utilities |
| Content rights | No third-party content |
| Age rating | 4+ (answer "None" to every question; no web browsing, no user-generated content shared with others) |
| Support URL | https://phonotype.outermost.studio (once live; must have a way to contact you) |
| Marketing URL | https://phonotype.outermost.studio |
| Privacy policy URL | https://phonotype.outermost.studio/privacy (needs a page; required for every app) |
| Copyright | © 2026 Todd Vanderlin |
| Price | Your call (not set by me) |

Other subtitle ideas: "Speak, it types" (15).

## Promotional text (170)

Hold a key, talk, let go. Clean, punctuated text appears wherever your cursor is. Speech recognition runs on your Mac.

## Description (4000)

Phono Type turns your voice into clean, finished text in any app.

Hold the fn key, say what you want to write, and let go. Phono Type transcribes it, removes the ums and false starts, fixes punctuation, and puts the text where your cursor is: in Mail, Slack, Notes, your code editor, anywhere you can type.

SPEAKS YOUR LANGUAGE
• Whisper speech recognition runs on your Mac, in 99 languages, with automatic language detection.
• Changed your mind mid-sentence? "Tuesday, no, Wednesday" comes out as "Wednesday".
• Say "new paragraph" or "comma" and get formatting; lists come out as lists.

FITS THE APP YOU'RE IN
• Casual in Messages and Slack, complete sentences in Mail, exact identifiers in Xcode and the terminal.
• Edit the tone for each kind of app, or pick a style per app.

COMMAND MODE
• Select text, hold fn + Control and say "make this friendlier", "translate to Spanish" or "turn this into bullets".
• With nothing selected, ask for something new: "write a short thank-you to Sam".

YOUR WORDS, YOUR WAY
• Dictionary: teach it names and jargon.
• Replacements: always spell a phrase the way you want.
• Snippets: say "my calendar link" and the whole link is inserted.

PRIVATE BY DEFAULT
• Speech and cleanup run on your Mac with open models (Whisper, Parakeet, Qwen), or with Apple's on-device speech and Apple Intelligence on macOS 26.
• History, dictionary and settings stay in a local database. No account, no sign-up, no tracking.
• Optional: bring your own Anthropic or OpenAI API key to use Claude or GPT for cleanup. Only the transcript is sent, never the audio, and only if you choose that engine.

DASHBOARD
• Words dictated, speaking speed, time saved and your streak.
• Searchable history: copy, see what was heard, or delete.

Requires a Mac with Apple silicon. The first launch downloads the speech and cleanup models (about 4.7 GB); after that they work offline.

## Keywords (100)

`dictation,speech to text,voice typing,transcribe,whisper,offline,private,voice to text,talk,writing` (99)

## What's new (1.0)

First release.

## App Review notes

> Phono Type is a dictation utility. It lives in the menu bar; open the dashboard from the menu bar icon or by launching the app again.
>
> To test: launch the app and wait for the models to download (about 4.7 GB; progress shows at the bottom left of the dashboard). Grant Input Monitoring when asked (System Settings › Privacy & Security › Input Monitoring), so the app can see when the fn key is held. Click into any text field (for example TextEdit), hold fn, say a sentence, and release. The text is typed at the cursor.
>
> Input Monitoring is used only to detect the dictation shortcut (a listen-only event tap; keystrokes are never recorded or stored). The app posts a single ⌘V keystroke to insert the text; this needs the "post events" permission. If that permission is declined, or "Paste automatically" is off in Settings, the text is copied and the user presses ⌘V. The app does not use the Accessibility API.
>
> The models are downloaded from Hugging Face (huggingface.co) as data files (weights); no executable code is downloaded. No account or login is needed. Cloud engines (Claude, OpenAI) are optional and need the user's own API key.

## App Privacy ("nutrition label")

Recommended answer: **Data Not Collected** is accurate for the default setup (nothing leaves the Mac, and you run no server).

The optional cloud engines send the transcript, with the user's own key, straight to Anthropic or OpenAI. Apple counts data sent to third parties that keep it longer than the request needs as "collected", and both companies keep API data for a while. The careful answer is:

- Data type: **User Content › Other User Content**
- Used for: **App Functionality**
- Linked to the user: **Yes** (entered this way: the transcript goes out under the user's own API account)
- Used for tracking: **No**

Pick one before submission; the careful answer is the safer one for review. Either way, the in-app line "Audio and text are processed on this Mac. Nothing is sent to any server." (Settings › Privacy, `sayo/ui/index.html`) needs to mention the cloud engines too. That's main's code; I didn't change it.

## Export compliance

`ITSAppUsesNonExemptEncryption = false` is in Info.plist: the app only uses HTTPS through the system, which is exempt. App Store Connect won't ask per build.

## Screenshots

`docs/app-store-screenshots/`, 2880×1800 (Mac App Store accepts 1280×800, 1440×900, 2560×1600, 2880×1800):

1. `home.png`: stats, words per day, where you dictate
2. `history.png`: searchable history
3. `style.png`: tone per app
4. `dictionary.png`: words and replacements
5. `snippets.png`: voice shortcuts
6. `settings.png`: shortcuts and options

They're the real dashboard (`sayo/ui/index.html` as bundled) rendered with demo data from a seeded database, not hand-drawn. They show the dashboard only. A better first screenshot would show the pill over a real app (Mail or Slack) mid-dictation, with a caption. That needs someone at the keyboard holding fn.

## Status in App Store Connect (2026-12-08)

Saved:
- 1.0 page: promotional text, description, keywords, support URL (GitHub repo for now), copyright, review notes, "Sign-in required" off, release set to manual.
- App Information: subtitle, Productivity / Utilities, content rights ("Yes, third-party content with the necessary rights": the downloaded models are openly licensed), age rating 4+.
- App Privacy: privacy policy URL (GitHub repo for now); Other User Content, App Functionality, linked, no tracking. Saved, **not published**.

Not done:
- Screenshots: App Store Connect blocks loading local files from scripts; drag the 6 files from `docs/app-store-screenshots/` into the Mac screenshot slot.
- Review contact (name, phone, email): left for you.
- Marketing URL: empty until phonotype.outermost.studio is live; then also switch the support and privacy URLs to it.
- Build: still processing; attach it on the 1.0 page once it's done.
