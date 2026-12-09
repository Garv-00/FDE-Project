"""Audio parser plugins (WAV, MP3, OGG/Opus, FLAC, M4A): local transcription with faster-whisper (CPU, int8) in a
worker subprocess killed at the time limit (Settings.ocr_timeout_s, shared with OCR). One segment per transcribed
phrase: page 1, y = its time as a fraction of the recording, `loc` = "00:00:05-00:00:09", conf = exp(avg_logprob).

Environment: AUDIO_MODEL (default base.en), AUDIO_MODEL_DIR (default data/models/whisper, relative to the project
root; the model is downloaded there on first use), AUDIO_MAX_SECONDS (default 600; longer recordings are refused)."""

import contextlib
import io
import json
import math
import os
import pickle
import subprocess
import sys
from pathlib import Path

from ingest.errors import IngestError
from ingest.registry import Limits, register
from ingest.schema import ParsedDocument, Segment

SRC = Path(__file__).resolve().parents[1]
MODEL = os.environ.get("AUDIO_MODEL", "base.en")
MODEL_DIR = str(SRC.parent / os.environ.get("AUDIO_MODEL_DIR", "data/models/whisper"))  # absolute paths stay absolute
MAX_SECONDS = float(os.environ.get("AUDIO_MAX_SECONDS", "600"))
RATE = 16_000
TOP, SPAN = 0.02, 0.83  # keep text above 0.88, where the invoice extractor treats text as a page footer
AUDIO_BRANDS = (b"M4A ", b"M4B ", b"M4P ", b"F4A ", b"F4B ")


def _mpeg_frame(h: bytes) -> bool:
    # frame sync (11 bits), a known MPEG version, layer II/III (layer I is unused and FF FE is a UTF-16 BOM),
    # not the "bad" bitrate index, not the reserved sample rate
    return (len(h) >= 4 and h[0] == 0xFF and h[1] & 0xE0 == 0xE0 and (h[1] >> 3) & 3 != 1 and (h[1] >> 1) & 3 in (1, 2)
            and h[2] >> 4 != 0xF and (h[2] >> 2) & 3 != 3)


def _m4a(h: bytes) -> bool:
    if h[4:8] != b"ftyp":
        return False
    box = h[8:min(int.from_bytes(h[:4], "big"), len(h))]  # major brand, version, compatible brands
    return any(box[i:i + 4] in AUDIO_BRANDS for i in range(0, len(box), 4))


CONTAINERS = {  # name: (mime, extension, magic test)
    "wav": ("audio/wav", "wav", lambda h: h[:4] == b"RIFF" and h[8:12] == b"WAVE"),
    "mp3": ("audio/mpeg", "mp3", lambda h: h.startswith(b"ID3") or _mpeg_frame(h)),
    "ogg": ("audio/ogg", "ogg", lambda h: h.startswith(b"OggS")),
    "flac": ("audio/flac", "flac", lambda h: h.startswith(b"fLaC")),
    "m4a": ("audio/mp4", "m4a", _m4a),
}


class AudioParser:
    version = f"1+whisper-{MODEL}"

    def __init__(self, name: str):
        self.name = f"audio-{name}"
        self.mime, self.extension, self._magic = CONTAINERS[name]

    def sniff(self, head: bytes) -> bool:
        return bool(self._magic(head))

    def parse(self, data: bytes, limits: Limits) -> ParsedDocument:
        status, *rest = _transcribe(data, limits.ocr_timeout_s)
        if status == "error":
            raise IngestError(*rest)
        duration, phrases = rest
        segs = []
        for start, end, text, logprob in phrases:
            y0, y1 = min(start / duration, 1.0), min(max(end, start) / duration, 1.0)
            segs.append(Segment(1, text, (0.05, TOP + y0 * SPAN, 0.95, TOP + max(y1, y0 + 1e-4) * SPAN),
                                round(min(max(math.exp(logprob), 0.0), 1.0), 3), f"{_hms(start)}-{_hms(end)}"))
        if not segs:
            raise IngestError("NO_TEXT", "No speech could be transcribed from the recording.")
        return ParsedDocument(f"{self.name}/{self.version}", self.mime, 1, segs)


def _hms(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"


def _transcribe(data: bytes, timeout: float) -> list:
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    proc = subprocess.Popen([sys.executable, "-m", "parsers.audio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, cwd=SRC)
    try:
        out, err = proc.communicate(pickle.dumps((data, MODEL, MODEL_DIR, MAX_SECONDS)), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise IngestError("TRANSCRIPTION_TIMEOUT", f"Transcribing the recording took longer than {timeout:g}s.") from None
    if proc.returncode != 0:
        raise RuntimeError(f"Transcription worker failed: {err.decode(errors='replace')[-500:]}")
    return json.loads(out)  # JSON, not pickle: the worker has handled untrusted audio


def _worker(data: bytes, model: str, model_dir: str, max_seconds: float) -> list:
    """Runs in the worker. -> ["ok", duration_s, [[start, end, text, avg_logprob]]] or ["error", code, message]"""
    import av
    import numpy as np

    chunks, n = [], 0
    try:
        with av.open(io.BytesIO(data), mode="r") as c:
            if not c.streams.audio:
                return ["error", "CORRUPT", "The file has no audio track."]
            rs = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            for frame in c.decode(c.streams.audio[0]):
                for f in rs.resample(frame):
                    chunks.append(f.to_ndarray().reshape(-1))
                    n += chunks[-1].size
                if n > max_seconds * RATE:  # decoded length, not the (untrusted) header's duration
                    return ["error", "TOO_LARGE", f"The recording is longer than the {max_seconds:g}-second limit."]
            chunks += [f.to_ndarray().reshape(-1) for f in rs.resample(None)]
    except (av.FFmpegError, ValueError, IndexError, OSError) as e:
        return ["error", "CORRUPT", f"The audio cannot be decoded: {e}"]
    audio = np.concatenate(chunks).astype(np.float32) / 32768 if chunks else np.zeros(0, np.float32)
    if audio.size < RATE // 10:
        return ["error", "NO_TEXT", "The recording is empty (less than 0.1 s of sound)."]
    from faster_whisper import WhisperModel

    m = WhisperModel(model, device="cpu", compute_type="int8", download_root=model_dir)
    phrases, _ = m.transcribe(audio, vad_filter=True)  # VAD: silence gives no text instead of invented words
    return ["ok", audio.size / RATE, [[p.start, p.end, p.text.strip(), p.avg_logprob] for p in phrases if p.text.strip()]]


for _name in CONTAINERS:
    register(AudioParser(_name))

if __name__ == "__main__":  # transcription worker: pickled job from our own parent on stdin -> JSON on stdout
    with contextlib.redirect_stdout(sys.stderr):  # library chatter must not corrupt the JSON answer
        result = _worker(*pickle.loads(sys.stdin.buffer.read()))
    sys.stdout.write(json.dumps(result))
