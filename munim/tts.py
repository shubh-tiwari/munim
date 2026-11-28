"""Text-to-speech for voice-note replies (Sarvam Bulbul) -> WhatsApp voice note (OGG/Opus, mono).

The spoken text is a fixed template filled with engine numbers (reports._spoken), not LLM text.
"""

from __future__ import annotations

import base64
import subprocess
import tempfile
from pathlib import Path

import httpx

from .config import settings

SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
MAX_CHARS = 2500


def available() -> bool:
    return bool(settings.sarvam_api_key)


def speak(text: str, out_path: Path) -> Path:
    """Synthesize `text` and write a WhatsApp-ready voice note (mono Opus in OGG) to out_path."""
    r = httpx.post(
        SARVAM_TTS_URL,
        headers={"api-subscription-key": settings.sarvam_api_key},
        json={
            "text": text[:MAX_CHARS],
            "language_code": settings.tts_language,
            "model": settings.tts_model,
            "speaker": settings.tts_speaker,
            "speech_sample_rate": 24000,
            "enable_preprocessing": True,   # reads "1,86,000" and "13.8" naturally
        },
        timeout=60,
    )
    r.raise_for_status()
    wav = base64.b64decode(r.json()["audios"][0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(wav)
        tmp.flush()
        to_voice_note(Path(tmp.name), out_path)
    return out_path


def to_voice_note(src: Path, out_path: Path) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-ac", "1", "-ar", "48000",
                    "-c:a", "libopus", "-b:a", "32k", "-application", "voip", str(out_path)], check=True)
