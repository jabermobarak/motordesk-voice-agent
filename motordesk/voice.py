"""16 kHz, little-endian mono PCM. A bounded energy gate with pre-roll and hangover."""

import math
import os
import struct
from collections import deque
from threading import Lock


class Segmenter:
    def __init__(self, threshold=0.018):
        self.threshold = threshold
        self.pre = deque(maxlen=5)
        self.audio = bytearray()
        self.quiet = 0

    def feed(self, frame):
        if len(frame) != 640:
            raise ValueError("Expected 320 signed 16-bit samples per frame")
        samples = struct.unpack("<320h", frame)
        level = math.sqrt(sum(x * x for x in samples) / 320) / 32768
        started = False
        if not self.audio:
            if level < self.threshold:
                self.pre.append(frame)
                return False, None
            self.audio.extend(b"".join(self.pre))
            self.pre.clear()
            started = True
        self.audio.extend(frame)
        self.quiet = self.quiet + 1 if level < self.threshold else 0
        if self.quiet >= 30 or len(self.audio) >= 32000 * 20:
            return started, self.flush()
        return started, None

    def flush(self):
        chunk = bytes(self.audio)
        self.audio.clear()
        self.pre.clear()
        self.quiet = 0
        return chunk if len(chunk) >= 3200 else None


_model = None
_model_lock = Lock()


def transcribe(chunk):
    import numpy as np
    from faster_whisper import WhisperModel

    global _model
    with _model_lock:
        if _model is None:
            _model = WhisperModel(
                os.getenv("WHISPER_MODEL", "small"), device="cpu", compute_type="int8"
            )
        pcm = np.frombuffer(chunk, dtype="<i2").astype(np.float32) / 32768
        segments, _ = _model.transcribe(
            pcm,
            language=os.getenv("VOICE_LANGUAGE", "ru"),
            beam_size=3,
            condition_on_previous_text=False,
        )
        return " ".join(s.text.strip() for s in segments).strip()


_speaker = None
_speaker_lock = Lock()


def speak(text):
    import io
    import wave

    from piper import PiperVoice

    global _speaker
    with _speaker_lock:
        if _speaker is None:
            _speaker = PiperVoice.load(os.environ["PIPER_MODEL"])
        out = io.BytesIO()
        with wave.open(out, "wb") as target:
            _speaker.synthesize_wav(text, target)
        return out.getvalue()
