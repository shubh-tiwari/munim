"""Speech-to-text for WhatsApp voice notes (OGG/Opus).

Two providers behind one `transcribe()`:
- Sarvam saaras:v4 (API, SARVAM_API_KEY): trained on Indian speech; best for Gujarati / Tamil /
  Marathi accents and code-mixing. Auto-detects the language. Business names go in as `keyterms`.
- faster-whisper (local, `pip install 'munim[voice]'`): no per-minute cost. Good for Hindi / Hinglish.
  `vad_filter=True` runs Silero VAD to drop shop noise and silence.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import httpx

from .config import settings

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
SARVAM_CHUNK_SECONDS = 25  # the sync endpoint is meant for clips under ~30 s


def vocabulary(conn: sqlite3.Connection) -> list[str]:
    """Party and item names: biases recognition toward spelling them correctly."""
    return [r[0] for r in conn.execute("SELECT name FROM parties UNION ALL SELECT name FROM items")]


def vocabulary_hint(conn: sqlite3.Connection) -> str:
    return "Bill, credit, udhaar, balance, payment, stock. " + ", ".join(vocabulary(conn))


def transcribe(audio_path: Path | str, hint: str = "", keyterms: list[str] | None = None) -> str:
    provider = settings.stt_provider
    if provider == "auto":
        provider = "sarvam" if settings.sarvam_api_key else "whisper"
    if provider == "sarvam":
        return _sarvam(Path(audio_path), keyterms or [])
    return _whisper(Path(audio_path), hint)


# ---------- Sarvam ----------

def _sarvam(path: Path, keyterms: list[str]) -> str:
    texts = []
    with tempfile.TemporaryDirectory() as tmp:
        for chunk in _split(path, Path(tmp)):
            with chunk.open("rb") as f:
                r = httpx.post(
                    SARVAM_STT_URL,
                    headers={"api-subscription-key": settings.sarvam_api_key},
                    files={"file": (chunk.name, f, "audio/ogg")},
                    data={"model": "saaras:v4", "language_code": "unknown", "mode": "codemix",
                          **({"keyterms": json.dumps(keyterms[:50], ensure_ascii=False)} if keyterms else {})},
                    timeout=60,
                )
            r.raise_for_status()
            texts.append(r.json().get("transcript", "").strip())
    return " ".join(t for t in texts if t)


def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip() or 0)


def _split(path: Path, tmp: Path) -> list[Path]:
    """Long voice notes are cut into ~25 s mono 16 kHz Opus pieces."""
    if _duration(path) <= SARVAM_CHUNK_SECONDS + 3:
        return [path]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(path), "-ac", "1", "-ar", "16000",
                    "-c:a", "libopus", "-f", "segment", "-segment_time", str(SARVAM_CHUNK_SECONDS),
                    str(tmp / "part%03d.ogg")], check=True)
    return sorted(tmp.glob("part*.ogg"))


# ---------- faster-whisper ----------

@lru_cache(maxsize=1)
def _model():
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("Voice notes need faster-whisper: pip install 'munim[voice]', or set SARVAM_API_KEY") from e
    return WhisperModel(settings.whisper_model, device="auto", compute_type="int8")


def _whisper(path: Path, hint: str) -> str:
    segments, _info = _model().transcribe(str(path), vad_filter=True, initial_prompt=hint or None, beam_size=5)
    return " ".join(seg.text.strip() for seg in segments).strip()
