"""Messages sent to parties, as WhatsApp message templates, in each party's language.

These are fixed texts, not LLM output, so messages about money go out exactly as
reviewed. The same definitions are used to (1) register templates with Meta
(`python -m munim.wa_templates register`), (2) send them, and (3) render the
preview text shown to the owner.

WhatsApp rules followed here: body <= 1024 chars, never starts or ends with a
variable, no two variables side by side, and every variable value is a single
line (newlines and tabs are stripped from values).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Party language -> WhatsApp template language code. Hinglish is Latin-script text, registered as "en";
# plain English uses "en_US" so both can exist under the same template name.
WA_LANG = {"hinglish": "en", "english": "en_US", "hindi": "hi", "gujarati": "gu", "tamil": "ta"}

INVOICE_NAME = "munim_invoice"            # header: DOCUMENT (the invoice PDF)
REMINDER_NAME = "munim_payment_reminder"  # header: DOCUMENT (account statement PDF)

# {{1}} name  {{2}} business  {{3}} invoice no  {{4}} amount  {{5}} due  {{6}} UPI link
INVOICE = {
    "hinglish": "Namaste {{1}} ji 🙏\n{{2}} se aapka bill *{{3}}*: *{{4}}*\nDue: {{5}}\nBill PDF upar hai. Payment ke liye: {{6}}\nDhanyavaad!",
    "hindi": "नमस्ते {{1}} जी 🙏\n{{2}} से आपका बिल *{{3}}*: *{{4}}*\nदेय तिथि: {{5}}\nबिल PDF ऊपर है। भुगतान के लिए: {{6}}\nधन्यवाद!",
    "gujarati": "નમસ્તે {{1}} 🙏\n{{2}} તરફથી આપનું બિલ *{{3}}*: *{{4}}*\nછેલ્લી તારીખ: {{5}}\nબિલ PDF ઉપર છે. ચુકવણી માટે: {{6}}\nઆભાર!",
    "tamil": "வணக்கம் {{1}} 🙏\n{{2}} உங்கள் பில் *{{3}}*: *{{4}}*\nகடைசி தேதி: {{5}}\nபில் PDF மேலே உள்ளது. பணம் செலுத்த: {{6}}\nநன்றி!",
    "english": "Hello {{1}} 🙏\nInvoice *{{3}}* from {{2}}: *{{4}}*\nDue: {{5}}\nThe PDF is attached above. Pay here: {{6}}\nThank you!",
}

# {{1}} name  {{2}} business  {{3}} amount  {{4}} bills (one line)  {{5}} UPI link
REMINDER = {
    "hinglish": "Namaste {{1}} ji 🙏\n{{2}} ki taraf se yaad dilana: aapka *{{3}}* baki hai.\nBills: {{4}}\nPayment ke liye: {{5}}\nDhanyavaad!",
    "hindi": "नमस्ते {{1}} जी 🙏\n{{2}} की ओर से याद दिलाना: आपका *{{3}}* बाकी है।\nबिल: {{4}}\nभुगतान के लिए: {{5}}\nधन्यवाद!",
    "gujarati": "નમસ્તે {{1}} 🙏\n{{2}} તરફથી યાદ અપાવીએ છીએ: આપના *{{3}}* બાકી છે.\nબિલ: {{4}}\nચુકવણી માટે: {{5}}\nઆભાર!",
    "tamil": "வணக்கம் {{1}} 🙏\n{{2}} சார்பாக நினைவூட்டல்: உங்கள் நிலுவைத் தொகை *{{3}}*.\nபில்கள்: {{4}}\nபணம் செலுத்த: {{5}}\nநன்றி!",
    "english": "Hello {{1}} 🙏\nGentle reminder from {{2}}: *{{3}}* is pending.\nBills: {{4}}\nPay here: {{5}}\nThank you!",
}

ON_RECEIPT = {"hinglish": "turant", "hindi": "तुरंत", "gujarati": "તરત", "tamil": "உடனடியாக", "english": "on receipt"}

FOOTER = "Munim · reply to this message for help"


@dataclass
class TemplateMsg:
    name: str
    language: str                       # party language key (hinglish, hindi, ...)
    params: list[str]
    header_document: Path | None = None
    body_table: dict = field(default_factory=dict, repr=False)

    @property
    def lang_code(self) -> str:
        return WA_LANG.get(self.language, "en")

    @property
    def text(self) -> str:
        """The message as the party will read it (for previews, CLI, logs)."""
        body = self.body_table.get(self.language, self.body_table["hinglish"])
        return re.sub(r"\{\{(\d+)\}\}", lambda m: self.params[int(m.group(1)) - 1], body)


def _clean(value: str) -> str:
    return re.sub(r"\s{2,}", " ", re.sub(r"[\n\t]", " ", str(value))).strip()


def _lang(language: str | None) -> str:
    language = (language or "hinglish").lower()
    return language if language in INVOICE else "hinglish"


def invoice_msg(language, name, business, number, amount, due, link, pdf: Path | None) -> TemplateMsg:
    lang = _lang(language)
    params = [name, business, number, amount, due or ON_RECEIPT[lang], link]
    return TemplateMsg(INVOICE_NAME, lang, [_clean(p) for p in params], pdf, INVOICE)


def reminder_msg(language, name, business, amount, bills, link, statement: Path | None) -> TemplateMsg:
    lang = _lang(language)
    params = [name, business, amount, bills, link]
    return TemplateMsg(REMINDER_NAME, lang, [_clean(p) for p in params], statement, REMINDER)


def definitions() -> list[dict]:
    """Payloads for POST /{WABA_ID}/message_templates (header_handle filled in at registration)."""
    samples = {
        INVOICE_NAME: ["Sharma Traders", "Gupta Building Materials", "INV/2026-27/0042", "₹22,420", "14 Dec 2026",
                       "upi://pay?pa=guptabm@okaxis&am=22420.00"],
        REMINDER_NAME: ["Sharma Traders", "Gupta Building Materials", "₹40,920",
                        "INV/2026-27/0007 ₹18,500 (12 Sep); INV/2026-27/0042 ₹22,420 (29 Nov)",
                        "upi://pay?pa=guptabm@okaxis&am=40920.00"],
    }
    out = []
    for name, table in ((INVOICE_NAME, INVOICE), (REMINDER_NAME, REMINDER)):
        for lang, body in table.items():
            out.append({
                "name": name,
                "language": WA_LANG[lang],
                "category": "UTILITY",
                "components": [
                    {"type": "HEADER", "format": "DOCUMENT", "example": {"header_handle": ["<filled at registration>"]}},
                    {"type": "BODY", "text": body, "example": {"body_text": [samples[name]]}},
                    {"type": "FOOTER", "text": FOOTER},
                ],
            })
    return out
