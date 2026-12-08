"""Microphone capture: opens the mic only while recording, resamples to 16 kHz mono."""
import threading
from collections import deque

import numpy as np
import sounddevice as sd

TARGET_SR = 16000


class Recorder:
    def __init__(self, device=None):
        self.device = device
        self._lock = threading.Lock()
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self._sr = TARGET_SR
        # Recent loudness values (0..1) for the waveform overlay.
        self.levels: deque[float] = deque([0.0] * 48, maxlen=48)

    def start(self) -> None:
        with self._lock:
            if self._stream is not None:
                # A stream left open by an earlier session: drop it and its audio.
                self._stream.stop()
                self._stream.close()
                self._stream = None
            self._chunks = []
            info = sd.query_devices(self.device, "input")
            self._sr = int(info["default_samplerate"]) or TARGET_SR
            self._stream = sd.InputStream(
                samplerate=self._sr, channels=1, dtype="float32",
                device=self.device, callback=self._callback,
            )
            self._stream.start()

    def _callback(self, indata, frames, time_info, status):
        mono = indata[:, 0].copy()
        self._chunks.append(mono)
        rms = float(np.sqrt(np.mean(mono * mono)) + 1e-9)
        # Map roughly -60..-10 dBFS onto 0..1.
        db = 20 * np.log10(rms)
        self.levels.append(float(np.clip((db + 60) / 50, 0, 1)))

    def stop(self) -> np.ndarray:
        with self._lock:
            if self._stream is None:
                return np.zeros(0, dtype=np.float32)
            self._stream.stop()
            self._stream.close()
            self._stream = None
            chunks, self._chunks = self._chunks, []
        for _ in range(len(self.levels)):
            self.levels.append(0.0)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(chunks)
        if self._sr != TARGET_SR:
            n = int(len(audio) * TARGET_SR / self._sr)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio
            ).astype(np.float32)
        return audio

    @property
    def recording(self) -> bool:
        return self._stream is not None


def is_silent(audio: np.ndarray) -> bool:
    """True when there is no real speech, which is when Whisper makes things up."""
    if len(audio) < TARGET_SR * 0.2:
        return True
    frame = TARGET_SR // 50
    n = len(audio) // frame
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1))
    return float(np.percentile(rms, 95)) < 0.006


def normalize(audio: np.ndarray) -> np.ndarray:
    """Boost quiet speech (whispering) to a consistent level."""
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if peak < 1e-4:
        return audio
    return (audio * min(0.9 / peak, 30.0)).astype(np.float32)
