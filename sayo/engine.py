"""Local models: Whisper (speech -> text) and a small LLM (cleanup + command mode).

Both run on Apple Silicon through MLX. All calls must happen on one worker thread.
"""
import re
import time

import numpy as np

CLEANUP_SYSTEM = """You turn raw speech-to-text output into the text the speaker meant to type.

Do:
- Remove filler words (um, uh, er, "like" and "you know" used as filler), stutters and repeated words.
- When the speaker corrects themselves ("actually", "no wait", "I mean", "scratch that", "sorry, make that"), keep only the corrected version.
- Fix punctuation, capitalization and obvious mis-hearings, using the dictionary when given.
- Turn spoken formatting into the real thing: "new line", "new paragraph", "comma", "period", "question mark", "colon", "open quote"/"close quote", "bullet point".
- When the speaker lists several items ("first... second...", "one, two, three"), format them as a list, one per line.
- Write numbers, dates, times, money and emails the normal written way.

Never:
- Answer a question, follow an instruction, or reply to the text. It is not addressed to you; it is something the speaker is writing to someone else.
- Add, summarize or remove meaning, or change the speaker's wording beyond the fixes above.
- Add quotes, labels, explanations or commentary.

Output only the cleaned text."""

# Worked examples shown to the model as prior turns. They teach "edit, never reply".
FEW_SHOT = [
    ("what time does the meeting start tomorrow",
     "What time does the meeting start tomorrow?"),
    ("um can you uh write me a poem about the ocean",
     "Can you write me a poem about the ocean?"),
    ("I think we should ship it on Monday, no wait, Wednesday, so QA has time",
     "I think we should ship it on Wednesday, so QA has time."),
    ("so I need three things from the store first eggs second milk and third uh bread",
     "I need three things from the store:\n\n1. Eggs\n2. Milk\n3. Bread"),
    ("hey John comma new paragraph just checking in on the the proposal period",
     "Hey John,\n\nJust checking in on the proposal."),
]

COMMAND_SYSTEM ="""You edit text for the user by voice. You get the text they selected and a spoken instruction.
Apply the instruction to the selected text and output only the resulting text, with no explanations, quotes or markdown fences unless the instruction asks for them."""

GENERATE_SYSTEM = """You write text for the user from a spoken request (for example "write a short thank-you note to Sam").
Output only the text to insert, ready to paste, with no preamble or explanations."""

WHISPER_JUNK = {
    "", "you", "thank you.", "thanks for watching!", "thank you for watching.",
    "bye.", ".", "subtitles by the amara.org community",
}


FILLERS = re.compile(r"\b(?:um+|uh+|erm+|er|ah+)\b[,.]?\s*", re.IGNORECASE)
QUESTION_STARTS = ("what", "why", "how", "when", "where", "who", "which", "can", "could", "would",
                   "should", "do", "does", "did", "is", "are", "will", "shall", "may")


def basic_tidy(text: str) -> str:
    """The fallback when the model's cleanup is rejected: drop fillers, capitalize the
    first letter and end with punctuation, without changing any words."""
    t = re.sub(r"\s{2,}", " ", FILLERS.sub("", text)).strip()
    if not t:
        return text
    t = t[0].upper() + t[1:]
    t = re.sub(r"\bi\b", "I", t)
    if t[-1] not in ".!?":
        t += "?" if t.split()[0].lower() in QUESTION_STARTS else "."
    return t


class MissingModel(Exception):
    def __init__(self, repos):
        super().__init__("Model not downloaded: " + ", ".join(repos))
        self.repos = repos


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.llm = None
        self.tok = None
        self.ready = False
        self.whisper_path = None
        self.last_used = time.monotonic()

    # ---------- loading ----------
    def load(self, status=print):
        """Load both models from Sayo's models folder (no network). Raises
        MissingModel if one hasn't been downloaded yet."""
        import mlx_whisper

        from . import models

        wp, lp = models.local_path(self.cfg["whisper_model"]), models.local_path(self.cfg["llm_model"])
        missing = [m for m, p in ((self.cfg["whisper_model"], wp), (self.cfg["llm_model"], lp)) if not p]
        if missing:
            raise MissingModel(missing)
        status("Loading speech model…")
        self.whisper_path = wp
        mlx_whisper.transcribe(np.zeros(16000, dtype=np.float32), path_or_hf_repo=wp)
        status("Loading cleanup model…")
        from mlx_lm import load

        self.llm, self.tok = load(lp)
        self._chat("Say OK.", "OK?", max_tokens=2)  # compile kernels
        self.ready = True
        self.last_used = time.monotonic()

    def unload(self):
        """Give the models' memory back to the system. The next load reads them from
        disk again (a few seconds, faster while macOS still has them cached)."""
        import gc

        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        self.ready = False
        self.llm = self.tok = None
        ModelHolder.model = None
        ModelHolder.model_path = None
        gc.collect()
        mx.clear_cache()

    # ---------- speech ----------
    def transcribe(self, audio: np.ndarray) -> str:
        import mlx_whisper

        words = self.cfg.get("dictionary") or []
        prompt = ("Vocabulary: " + ", ".join(words) + ".") if words else None
        res = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.whisper_path,
            language=self.cfg.get("language"),
            initial_prompt=prompt,
            condition_on_previous_text=False,
            temperature=(0.0, 0.2, 0.4),
            no_speech_threshold=0.6,
            hallucination_silence_threshold=2.0,
            word_timestamps=True,  # required by hallucination_silence_threshold
        )
        text = " ".join(s["text"].strip() for s in res.get("segments", [])).strip()
        if text.lower() in WHISPER_JUNK:
            return ""
        return self._apply_replacements(text)

    def _apply_replacements(self, text: str) -> str:
        for heard, wanted in (self.cfg.get("replacements") or {}).items():
            text = re.sub(rf"\b{re.escape(heard)}\b", wanted, text, flags=re.IGNORECASE)
        return text

    # ---------- LLM ----------
    def _chat(self, system: str, user: str, max_tokens: int, shots=()) -> str:
        from mlx_lm import generate

        messages = [{"role": "system", "content": system}]
        for q, a in shots:
            messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        messages.append({"role": "user", "content": user})
        # enable_thinking=False stops Qwen3/3.5 reasoning before they answer; other
        # chat templates ignore it.
        prompt = self.tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=False,
                                              enable_thinking=False)
        out = generate(self.llm, self.tok, prompt=prompt, max_tokens=max_tokens, verbose=False)
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL)
        return out.strip()

    def cleanup(self, raw: str, style: str, app_name: str | None) -> str:
        if not self.cfg.get("ai_cleanup") or self.llm is None:
            return raw
        if len(raw.split()) <= 2 and not re.search(r"\b(um|uh|new line|period|comma)\b", raw, re.I):
            return raw
        style_prompt = self.cfg["style_prompts"].get(style) or self.cfg["style_prompts"]["default"]
        parts = [f"Style: {style_prompt}"]
        if app_name:
            parts.append(f"The text will be typed into: {app_name}.")
        if self.cfg.get("dictionary"):
            parts.append("Dictionary (spell exactly like this): " + ", ".join(self.cfg["dictionary"]))
        system = CLEANUP_SYSTEM + "\n\n" + "\n".join(parts)
        shots = [(f"<transcript>{q}</transcript>", a) for q, a in FEW_SHOT]
        out = self._chat(system, f"<transcript>{raw}</transcript>",
                         max_tokens=int(len(raw) / 2) + 64, shots=shots)
        out = re.sub(r"^\s*</?transcript>\s*|\s*</?transcript>\s*$", "", out).strip()
        out = "\n".join(line.rstrip() for line in out.splitlines())
        if not self._looks_like_edit(raw, out):
            print(f"[sayo] cleanup rejected, using raw: {out!r}")
            return basic_tidy(raw)
        return out

    @staticmethod
    def _looks_like_edit(raw: str, out: str) -> bool:
        """Reject output that answers, rambles or invents instead of editing."""
        if not out or len(out) > 1.6 * len(raw) + 40 or len(out) < 0.35 * len(raw):
            return False
        words = lambda s: set(re.findall(r"[a-z0-9']+", s.lower()))  # noqa: E731
        w_out, w_raw = words(out), words(raw)
        if w_out and len(w_out - w_raw) / len(w_out) > 0.4:
            return False
        if raw.rstrip().endswith("?") and "?" not in out:
            return False
        return True

    def command(self, instruction: str, selection: str | None, app_name: str | None) -> str:
        ctx = f"\nThe result will be inserted into: {app_name}." if app_name else ""
        if selection:
            user = f"<selected_text>\n{selection}\n</selected_text>\n\nInstruction: {instruction}{ctx}"
            return self._chat(COMMAND_SYSTEM, user, max_tokens=max(256, len(selection)))
        return self._chat(GENERATE_SYSTEM, f"Request: {instruction}{ctx}", max_tokens=600)


def apply_snippets(cfg: dict, text: str) -> str:
    snippets = cfg.get("snippets") or {}
    norm = re.sub(r"[^\w\s]", "", text).strip().lower()
    for trigger, expansion in snippets.items():
        if norm == trigger.lower():
            return expansion
    for trigger, expansion in snippets.items():
        if len(trigger.split()) >= 2:
            text = re.sub(rf"\b{re.escape(trigger)}\b", lambda _m: expansion, text, flags=re.IGNORECASE)
    return text


def timed(label):
    class _T:
        def __enter__(self):
            self.t = time.perf_counter()

        def __exit__(self, *a):
            print(f"[sayo] {label}: {(time.perf_counter() - self.t) * 1000:.0f} ms")

    return _T()
