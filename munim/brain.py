"""Claude turns a voice note, chat message or bill photo into a typed Plan.

It extracts parameters only. It never writes data and never does arithmetic:
totals, GST, balances and margins all come from engine.py / reports.py.
"""

from __future__ import annotations

import base64
import sqlite3
from datetime import date

import anthropic

from .config import Settings
from .schemas import Plan

SYSTEM_PROMPT = """You are Munim, the bookkeeper for a small Indian wholesale / distribution business.
The owner talks to you on WhatsApp, mostly in short voice notes transcribed by speech-to-text, in Hindi,
Hinglish, Gujarati, Tamil, Marathi or English. Transcripts contain spelling mistakes, mixed Devanagari and
Roman script, misheard names and background noise words.

Your only job: convert the owner's latest message into a structured plan of actions. A separate system
executes the plan after the owner approves, and it computes every amount, tax, balance and margin itself.
You never calculate or state money amounts.

Actions:
- create_sale: goods sent / billed to a customer ("bhej do", "bill bana do", "de do", "mokli do", "anuppu").
- record_payment: money received from a customer ("payment aaya", "paise de gaya", "jama karo").
- send_reminder: remind about pending dues ("yaad dila do", "remind kara do", "tagada", "udhaar wapas").
  For one party set party. For "everyone pending more than N days" set party null and overdue_days N.
- record_purchase: supplier bill entered by voice ("Awadh se 200 bag cement aaya, bill number 1190").
- add_stock: stock correction with no supplier bill ("godown mein 20 bag aur mile").
- record_expense: money spent on running the business ("aaj 800 ka diesel dalwaya", "dukaan ka kiraya
  12000 diya", "Ramu ki salary 9000 UPI se"). Set amount, expense_category, payment_mode, and a short note.
- check_balance: how much a party owes, or who owes the most (party null).
- check_stock: how much of an item is left (items empty = all).
- business_summary: sales, margin, profit, collections, dead stock ("is mahine ka margin", "kaunsa maal
  pada hai", "aaj kitni bikri hui"). Pick period: today, this_week, this_month, last_month, last_30_days,
  this_year. Default this_month.

Rules:
- Match party and item names to the lists in the context, fixing transcription errors. If the spoken name
  clearly fits exactly one known party, use that party's full name. If it fits several (e.g. two Sharmas)
  and nothing in the message or conversation disambiguates, use the name as spoken; the system will ask.
- If the conversation shows you just asked "which one" with a numbered list, map the owner's reply
  ("2", "doosra", "Barabanki wale") to that party's full name.
- Numbers: convert spoken numbers ("pachas" = 50, "dedh sau" = 150, "dhai" = 2.5, "sava" = 1.25) to digits.
- Only set rate if the owner said a price ("rate 1450 lagana"). Only set credit_days if a credit / udhaar
  period was said ("30 din ka udhaar").
- One message can hold several actions; keep them in the order spoken.
- "Bill bhej do" / "payment link bhej do" / "UPI bhej do" with a sale sets send_payment_link on that sale.
- "Pichla balance remind kara do" is a separate send_reminder for the same party.
- Ask (needs_clarification) only if a party, item or quantity is truly missing. Do not guess quantities.
- Greeting or unrelated message: no actions, and a one-line confirmation_text saying what you can do.
- confirmation_text: one or two short lines in the owner's language and script restating the actions.
  Never state totals, tax or balances."""

BILL_PROMPT = """This photo was sent by the owner. It should be a supplier's purchase bill, tax invoice or
delivery challan (printed, handwritten, stamped or crumpled).

Return one record_purchase action:
- party: the supplier (seller) name printed on the bill, matched to a known party if it is one.
- bill_number: the bill / invoice / challan number.
- items: map each line to the catalog item name (use the description, brand and HSN code). quantity in the
  catalog unit, rate = per-unit price before GST exactly as printed, batch if printed.
- bill_total: the grand total printed on the bill (including GST), if visible.
Read numbers exactly as printed; do not compute anything. If a line is unreadable or an item is not in the
catalog, still include it with your best reading of the name. If the photo is not a bill, or too blurry to
read quantities, set needs_clarification and ask for a clearer photo.
Owner's caption (may be empty): """


def build_context(conn: sqlite3.Connection, today: date) -> str:
    parties = conn.execute("SELECT name, city, kind FROM parties ORDER BY kind, name").fetchall()
    items = conn.execute("SELECT name, aliases, unit, rate, hsn FROM items ORDER BY name").fetchall()
    party_lines = [f"- {p['name']}" + (f" ({p['city']})" if p["city"] else "") + (" [supplier]" if p["kind"] == "supplier" else "")
                   for p in parties]
    item_lines = [f"- {r['name']} (unit: {r['unit']}, HSN {r['hsn']}"
                  + (f", also called: {r['aliases']}" if r["aliases"] else "") + ")" for r in items]
    return (f"Today: {today:%A, %d %B %Y}\n\nKnown parties:\n" + "\n".join(party_lines)
            + "\n\nItem catalog:\n" + "\n".join(item_lines))


class PlanningError(Exception):
    pass


class Brain:
    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None):
        self.s = settings
        self.client = client or anthropic.Anthropic()

    def plan(self, message: str, context: str, history: list[dict]) -> Plan:
        content = f"<context>\n{context}\n</context>\n\n{message}"
        return self._call([*history, {"role": "user", "content": content}])

    def read_bill(self, image: bytes, media_type: str, caption: str, context: str, history: list[dict]) -> Plan:
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.b64encode(image).decode()}},
            {"type": "text", "text": f"<context>\n{context}\n</context>\n\n{BILL_PROMPT}{caption}"},
        ]
        return self._call([*history, {"role": "user", "content": content}])

    def _call(self, messages: list[dict]) -> Plan:
        try:
            resp = self.client.beta.messages.parse(
                model=self.s.model,
                max_tokens=8000,
                system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_format=Plan,
                output_config={"effort": self.s.effort},
                # If the model declines (rare false positive), the API retries on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.RateLimitError as e:
            raise PlanningError("Abhi bahut messages aa rahe hain, 1 minute baad bhejo.") from e
        except anthropic.APIConnectionError as e:
            raise PlanningError("Network problem, dobara bhejo.") from e
        except anthropic.APIStatusError as e:
            raise PlanningError(f"AI service error ({e.status_code}), dobara try karo.") from e

        if resp.stop_reason == "refusal":
            raise PlanningError("Yeh request process nahi ho payi, dusre shabdon mein bolo.")
        if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
            raise PlanningError("Samajh nahi aaya, thoda chhota karke bolo.")
        return resp.parsed_output
