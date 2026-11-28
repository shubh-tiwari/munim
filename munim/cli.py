"""Chat with Munim in the terminal -- same flow as WhatsApp, no Meta account needed.

    python -m munim.cli
    👤 Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar
    👤 haan
    👤 Jin logon ka 45 din se upar payment pending hai, unko aaj reminder bhej do
    👤 Is mahine ka margin kitna raha aur kaunsa item dead stock pada hai?
    👤 /photo bill.jpg            (supplier bill / challan)
    👤 /voice note.ogg            (needs: pip install 'munim[voice]')
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from .agent import Munim
from .config import settings
from .db import connect
from .seed import seed

OWNER = "owner"


def main() -> None:
    conn = connect(settings.db_path)
    seed(conn, settings)
    munim = Munim(conn, settings)
    print(f"Munim — {settings.business_name}. Hindi / Hinglish / Gujarati / Tamil. Ctrl+C to quit.\n")
    while True:
        try:
            line = input("👤 ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        image = None
        if line.startswith(("/voice ", "/photo ")):
            cmd, _, rest = line.partition(" ")
            path, _, caption = rest.strip().partition(" ")
            path = Path(path).expanduser()
            if not path.exists():
                print(f"File not found: {path}")
                continue
            if cmd == "/voice":
                from . import stt

                line = stt.transcribe(path, hint=stt.vocabulary_hint(conn), keyterms=stt.vocabulary(conn))
                print(f"🗣️  {line}")
            else:
                image = (path.read_bytes(), mimetypes.guess_type(path.name)[0] or "image/jpeg")
                line = caption
        reply = munim.handle(OWNER, line, image=image)
        print(f"\n🤖 {reply.to_owner}")
        if reply.needs_approval:
            print("   [ ✅ Approve ]  [ ❌ Cancel ]")
        for path in reply.attachments:
            print(f"   📎 {path.resolve()}")
        if reply.voice_text:
            from . import tts

            if tts.available():
                note = tts.speak(reply.voice_text, settings.data_dir / "voice" / "last-reply.ogg")
                print(f"   🔊 {note.resolve()}")
            else:
                print(f"   🔊 (set SARVAM_API_KEY for audio) {reply.voice_text}")
        for out in reply.outbox:
            print(f"\n   📱 → +{out.to} [template {out.template.name}/{out.template.lang_code}]:\n   "
                  + out.text.replace("\n", "\n   "))
            for path in out.attachments:
                print(f"   📎 {path.resolve()}")
        print()


if __name__ == "__main__":
    main()
