"""WhatsApp Cloud API webhook.

Run:  uvicorn munim.whatsapp:app --port 8000
Point the Meta app's webhook at https://<public-url>/webhook (ngrok / cloudflared for local dev).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import mimetypes
import os
import tempfile
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, Response

from . import stt, tally, tts
from .agent import Munim, Reply
from .config import settings
from .db import connect
from .engine import OutMsg
from .seed import seed

log = logging.getLogger("munim.whatsapp")
app = FastAPI(title="Munim")
conn = connect(settings.db_path)
seed(conn, settings)
munim = Munim(conn, settings)
GRAPH = f"https://graph.facebook.com/{settings.wa_graph_version}"
AUTH = {"Authorization": f"Bearer {settings.wa_token}"}


@app.get("/webhook")
def verify(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
           challenge: str = Query(alias="hub.challenge")):
    if mode == "subscribe" and settings.wa_verify_token and hmac.compare_digest(token, settings.wa_verify_token):
        return Response(content=challenge, media_type="text/plain")
    raise HTTPException(status_code=403)


@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks):
    body = await request.body()
    if settings.wa_app_secret:
        sig = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(settings.wa_app_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise HTTPException(status_code=401)
    payload = await request.json()
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                background.add_task(process_message, msg)  # ack fast; Meta retries slow webhooks
    return {"ok": True}


def process_message(msg: dict) -> None:
    msg_id, sender, kind = msg.get("id"), msg.get("from"), msg.get("type")
    if conn.execute("SELECT 1 FROM processed_messages WHERE id=?", (msg_id,)).fetchone():
        return
    conn.execute("INSERT INTO processed_messages(id) VALUES (?)", (msg_id,))
    try:
        heard = ""
        if kind == "text":
            reply = munim.handle(sender, msg["text"]["body"])
        elif kind == "audio":
            send_text(sender, "🎧 Sun raha hoon...")
            audio, _ = download_media(msg["audio"]["id"])
            text = transcribe(audio)
            heard = f"🗣️ _{text}_\n\n"
            reply = munim.handle(sender, text)
        elif kind == "image":
            send_text(sender, "🧾 Bill padh raha hoon...")
            data, mime = download_media(msg["image"]["id"])
            reply = munim.handle(sender, msg["image"].get("caption", ""), image=(data, mime or "image/jpeg"))
        elif kind == "interactive" and msg["interactive"].get("type") == "button_reply":
            reply = munim.handle(sender, msg["interactive"]["button_reply"]["id"])  # "approve" / "cancel"
        else:
            send_text(sender, "Abhi text, voice note aur bill ki photo samajhta hoon 🙏")
            return
        deliver(sender, reply, heard)
    except Exception:
        log.exception("failed to handle message %s", msg_id)
        send_text(sender, "⚠️ Kuch gadbad hui, dobara bhejo.")


def deliver(owner: str, reply: Reply, prefix: str = "") -> None:
    text = prefix + reply.to_owner
    if reply.needs_approval:
        send_buttons(owner, text)
    else:
        send_text(owner, text)
    for path in reply.attachments:
        send_file(owner, path)
    if reply.voice_text and tts.available():
        try:
            with tempfile.TemporaryDirectory() as tmp:
                send_voice(owner, tts.speak(reply.voice_text, Path(tmp) / "reply.ogg"))
        except Exception:
            log.exception("voice reply failed")  # the text reply already went out
    for out in reply.outbox:
        send_template(out)


def transcribe(audio: bytes) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "note.ogg"
        path.write_bytes(audio)
        return stt.transcribe(path, hint=stt.vocabulary_hint(conn), keyterms=stt.vocabulary(conn))


# ---------- Tally desktop agent API (python -m munim.tally sync --server ... --token ...) ----------

def _tally_auth(request: Request) -> None:
    token = os.getenv("TALLY_SYNC_TOKEN", "")
    given = request.headers.get("Authorization", "").removeprefix("Bearer ")
    if not token or not hmac.compare_digest(given, token):
        raise HTTPException(status_code=401)


@app.get("/tally/jobs")
def tally_jobs(request: Request):
    _tally_auth(request)
    return tally.pending_jobs(conn, settings)


@app.post("/tally/ack")
async def tally_ack(request: Request):
    _tally_auth(request)
    body = await request.json()
    tally.ack(conn, int(body["id"]), bool(body["ok"]), body.get("error"), body.get("party_id"))
    return {"ok": True}


# ---------- Graph API ----------

def download_media(media_id: str) -> tuple[bytes, str | None]:
    with httpx.Client(timeout=30, headers=AUTH) as client:
        meta = client.get(f"{GRAPH}/{media_id}")
        meta.raise_for_status()
        info = meta.json()
        data = client.get(info["url"])
        data.raise_for_status()
    return data.content, info.get("mime_type")


def _post(payload: dict) -> None:
    if not (settings.wa_token and settings.wa_phone_number_id):
        log.warning("WhatsApp not configured; would send: %s", payload)
        return
    r = httpx.post(f"{GRAPH}/{settings.wa_phone_number_id}/messages", headers=AUTH,
                   json={"messaging_product": "whatsapp", **payload}, timeout=20)
    if r.status_code >= 400:
        log.error("WhatsApp send failed %s: %s", r.status_code, r.text)


def send_text(to: str, text: str) -> None:
    _post({"to": to, "type": "text", "text": {"body": text[:4096], "preview_url": False}})


def send_buttons(to: str, text: str) -> None:
    """Draft with 1-tap Approve / Cancel. Interactive bodies max out at 1024 chars."""
    if len(text) > 1000:
        send_text(to, text)
        text = "Upar wala draft save karna hai?"
    _post({"to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": text},
        "action": {"buttons": [
            {"type": "reply", "reply": {"id": "approve", "title": "✅ Approve"}},
            {"type": "reply", "reply": {"id": "cancel", "title": "❌ Cancel"}},
        ]},
    }})


def send_template(out: OutMsg) -> None:
    """Party messages always go as approved templates, so they work outside the 24h window."""
    t = out.template
    components = []
    if t.header_document:
        media_id = upload(t.header_document)
        if media_id is None:
            return
        components.append({"type": "header", "parameters": [{"type": "document", "document": {"id": media_id}}]})
    components.append({"type": "body", "parameters": [{"type": "text", "text": p} for p in t.params]})
    _post({"to": out.to, "type": "template",
           "template": {"name": t.name, "language": {"code": t.lang_code}, "components": components}})


def send_voice(to: str, path: Path) -> None:
    media_id = upload(path, "audio/ogg")
    if media_id:
        _post({"to": to, "type": "audio", "audio": {"id": media_id, "voice": True}})


def upload(path: Path, mime: str | None = None) -> str | None:
    if not (settings.wa_token and settings.wa_phone_number_id):
        log.warning("WhatsApp not configured; would upload %s", path)
        return None
    mime = mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    with path.open("rb") as f:
        up = httpx.post(f"{GRAPH}/{settings.wa_phone_number_id}/media", headers=AUTH, timeout=60,
                        data={"messaging_product": "whatsapp", "type": mime},
                        files={"file": (path.name, f, mime)})
    if up.status_code >= 400:
        log.error("media upload failed %s: %s", up.status_code, up.text)
        return None
    return up.json()["id"]


def send_file(to: str, path: Path) -> None:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    media_id = upload(path, mime)
    if media_id is None:
        return
    if mime.startswith("image/"):
        _post({"to": to, "type": "image", "image": {"id": media_id}})
    else:
        _post({"to": to, "type": "document", "document": {"id": media_id, "filename": path.name}})
