"""Conversation flow: message / photo in -> plan -> DRAFT -> owner approves -> execute -> receipt out.

This explicit state machine (pending table + approve/cancel) is the
"Check credit -> Ask approval -> Generate invoice" graph; it needs no framework.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .brain import Brain, PlanningError, build_context
from .config import Settings
from .engine import Engine, OutMsg, Result
from .money import D, inr
from .schemas import READ_ONLY_ACTIONS, Plan

YES = {"haan", "haa", "ha", "han", "haan ji", "ha ji", "yes", "y", "ok", "okay", "confirm", "approve", "approved",
       "theek hai", "thik hai", "kar do", "kardo", "done", "ho", "हाँ", "हां", "हा", "ठीक है", "हाँ जी", "હા", "ஆம்",
       "சரி", "👍"}
NO = {"nahi", "nahin", "na", "no", "n", "cancel", "mat karo", "rehne do", "नहीं", "ना", "ના", "வேண்டாம்", "❌"}

HISTORY_TURNS = 6
APPROVE_HINT = "👉 *Approve* karo ya *Cancel* — tab tak sab DRAFT hai."


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\sऀ-ൿ👍❌]", "", text.strip().lower()).strip()


def _confirmation(text: str) -> bool | None:
    """True for "haan" / "haan bhej do" / "✅ Approve", False for "nahi" / "cancel karo", None otherwise."""
    phrase = _normalize(text)
    words = phrase.split()
    if phrase in NO or (words and words[0] in NO):
        return False
    if phrase in YES or (words and words[0] in YES and len(words) <= 4):
        return True
    return None


@dataclass
class Reply:
    to_owner: str
    needs_approval: bool = False                            # show Approve / Cancel buttons
    attachments: list[Path] = field(default_factory=list)   # invoice PDFs, charts for the owner
    outbox: list[OutMsg] = field(default_factory=list)      # messages to parties
    voice_text: str | None = None                           # speak this back as a voice note


class Munim:
    def __init__(self, conn: sqlite3.Connection, settings: Settings, brain: Brain | None = None,
                 today: date | None = None, make_pdfs: bool = True):
        self.conn = conn
        self.s = settings
        self.brain = brain or Brain(settings)
        self._today = today
        self.make_pdfs = make_pdfs
        self._lock = threading.Lock()  # one SQLite connection, serialize access

    @property
    def today(self) -> date:
        return self._today or date.today()

    def handle(self, sender: str, text: str = "", image: tuple[bytes, str] | None = None) -> Reply:
        """text: typed message or voice transcript. image: (bytes, media_type) of a bill photo."""
        with self._lock:
            reply = self._handle(sender, text.strip(), image)
            self._remember(sender, text or "(photo of a bill)", reply.to_owner)
            return reply

    # ---------- flow ----------

    def _handle(self, sender: str, text: str, image: tuple[bytes, str] | None) -> Reply:
        if self.s.owner_phones and sender not in self.s.owner_phones:
            return Reply("Yeh number registered nahi hai. Owner se add karwayein.")
        if not text and not image:
            return Reply("Kuch sunai nahi diya, dobara bolo.")

        pending = self._pop_pending(sender)
        if pending is not None and not image:
            answer = _confirmation(text)
            if answer is True:
                return self._execute(pending)
            if answer is False:
                return Reply("❌ Cancel kar diya. Kuch save nahi hua.")
            # anything else: a fresh / corrected instruction replaces the draft

        context = build_context(self.conn, self.today)
        try:
            if image:
                plan = self.brain.read_bill(image[0], image[1], text, context, self._history(sender))
            else:
                plan = self.brain.plan(text, context, self._history(sender))
        except PlanningError as e:
            return Reply(f"⚠️ {e}")

        if plan.needs_clarification:
            return Reply(plan.clarification_question or "Thoda detail mein batao?")
        if not plan.actions:
            return Reply(plan.confirmation_text)
        if all(a.type in READ_ONLY_ACTIONS for a in plan.actions):
            return self._execute(plan)

        preview = self._engine().run(plan, dry_run=True)
        if not preview.ok:
            return Reply("\n".join(preview.errors))

        threshold = D(self.s.auto_approve_below)
        if threshold > 0 and not preview.warnings and preview.value < threshold:
            reply = self._execute(plan)
            reply.to_owner = f"⚡ Auto-approved ({inr(threshold)} se kam)\n" + reply.to_owner
            return reply

        self._save_pending(sender, plan)
        return Reply(f"📝 *DRAFT* — {plan.confirmation_text}\n\n{_body(preview)}\n\n{APPROVE_HINT}",
                     needs_approval=True)

    def _execute(self, plan: Plan) -> Reply:
        result = self._engine().run(plan, dry_run=False)
        if not result.ok:
            return Reply("⚠️ Kuch save nahi hua:\n" + "\n".join(result.errors))
        done = "" if all(a.type in READ_ONLY_ACTIONS for a in plan.actions) else "✅ Ho gaya!\n\n"
        return Reply(done + _body(result), attachments=result.attachments, outbox=result.outbox,
                     voice_text=result.voice_text)

    def _engine(self) -> Engine:
        return Engine(self.conn, self.s, self.today, make_pdfs=self.make_pdfs)

    # ---------- state ----------

    def _pop_pending(self, sender: str) -> Plan | None:
        row = self.conn.execute(
            "SELECT plan_json FROM pending WHERE sender=? AND created_at > datetime('now', '-30 minutes')", (sender,)
        ).fetchone()
        self.conn.execute("DELETE FROM pending WHERE sender=?", (sender,))
        return Plan.model_validate_json(row["plan_json"]) if row else None

    def _save_pending(self, sender: str, plan: Plan) -> None:
        self.conn.execute("INSERT OR REPLACE INTO pending(sender, plan_json) VALUES (?, ?)",
                          (sender, plan.model_dump_json()))

    def _history(self, sender: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT role, content FROM messages WHERE sender=? ORDER BY id DESC LIMIT ?", (sender, HISTORY_TURNS * 2)
        ).fetchall()[::-1]
        while rows and rows[0]["role"] != "user":  # must start with a user turn
            rows = rows[1:]
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def _remember(self, sender: str, user_text: str, reply_text: str) -> None:
        self.conn.executemany("INSERT INTO messages(sender, role, content) VALUES (?, ?, ?)",
                              [(sender, "user", user_text or "(empty)"), (sender, "assistant", reply_text)])


def _body(res: Result) -> str:
    parts = list(res.lines)
    if res.warnings:
        parts.append("\n".join(res.warnings))
    return "\n\n".join(parts)
