"""Pipeline test without a mic: synthesize speech with `say`, run Whisper + cleanup."""
import subprocess, sys, tempfile, time, os
import numpy as np
from sayo import config
from sayo.engine import Engine, apply_snippets, timed
from sayo.audio import normalize, is_silent

CASES = [
    ("default", "Um so I think we should, uh, meet on Tuesday at 3, actually no, make that 4 pm to go over the, the roadmap."),
    ("casual", "hey are you free for lunch tomorrow question mark"),
    ("formal", "Hi Sam new paragraph thanks for sending the deck over. I have three notes first the timeline is tight second we need budget approval third uh legal should review it new paragraph best Tom"),
    ("default", "What is the capital of France"),
    ("default", "Can you summarize this document for me and send it to Priya"),
    ("code", "run npm install then open the file src slash app dot tsx and rename the function get user to fetch user"),
    ("default", "so the plan is uh we launch the beta on the fifteenth um no sorry the twentieth and then we collect feedback for two weeks"),
]

def synth(text):
    d = tempfile.mkdtemp()
    aiff, wav = os.path.join(d, "a.aiff"), os.path.join(d, "a.wav")
    subprocess.run(["say", "-o", aiff, text], check=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", aiff, "-ar", "16000", "-ac", "1", "-f", "f32le", wav], check=True)
    return np.fromfile(wav, dtype=np.float32)

from sayo.store import Store
cfg = Store().build_cfg()
if os.environ.get("LLM"): cfg["llm_model"] = os.environ["LLM"]
print("LLM:", cfg["llm_model"])
e = Engine(cfg)
t = time.perf_counter(); e.load(); print(f"load {time.perf_counter()-t:.1f}s")
print("silence detected:", is_silent(np.zeros(16000*2, dtype=np.float32)))
for style, text in CASES:
    audio = normalize(synth(text))
    with timed("whisper"): raw = e.transcribe(audio)
    with timed("cleanup"): clean = e.cleanup(raw, style, None)
    print(f"\n[{style}] RAW:   {raw}\n[{style}] CLEAN: {clean}\n")
with timed("command"):
    print("CMD:", e.command("make this more polite", "send me the file now", "Mail"))
print("SNIPPET:", apply_snippets(cfg, "My calendar link."))
