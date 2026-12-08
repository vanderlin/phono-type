"""Bridge to Apple's on-device speech recognizer and Apple Intelligence model.

Both live in Swift-only frameworks, so a small helper (packaging/sayo_apple.swift) does the
work. It is compiled on first use and kept running; requests are JSON lines over a pipe.
"""
import json
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

from . import config

SOURCE = Path(__file__).resolve().parent.parent / "packaging" / "sayo_apple.swift"
BINARY = config.APP_DIR / "bin" / "sayo-apple"


class AppleError(Exception):
    pass


class Helper:
    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()

    def _build(self):
        if BINARY.exists() and BINARY.stat().st_mtime >= SOURCE.stat().st_mtime:
            return
        BINARY.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["xcrun", "swiftc", "-O", "-parse-as-library", str(SOURCE), "-o", str(BINARY)],
                           capture_output=True, text=True)
        if r.returncode:
            raise AppleError("Couldn't build the Apple helper (needs the Xcode command line tools): "
                             + r.stderr[-400:])

    def _start(self):
        if self.proc and self.proc.poll() is None:
            return
        self._build()
        self.proc = subprocess.Popen([str(BINARY)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, bufsize=1)

    def request(self, **req) -> dict:
        with self.lock:
            self._start()
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            self.stop()
            raise AppleError("The Apple helper stopped unexpectedly")
        res = json.loads(line)
        if not res.get("ok"):
            raise AppleError(res.get("error") or "Apple engine failed")
        return res

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc = None

    # ------------------------------------------------------------------
    def status(self) -> dict:
        return self.request(op="status")

    def transcribe(self, audio: np.ndarray, language: str | None) -> str:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as f:
            with wave.open(f.name, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
            req = {"op": "transcribe", "path": f.name}
            if language:
                req["locale"] = language
            return self.request(**req)["text"]

    def chat(self, system: str, prompt: str) -> str:
        return self.request(op="chat", system=system, prompt=prompt)["text"]


HELPER = Helper()
