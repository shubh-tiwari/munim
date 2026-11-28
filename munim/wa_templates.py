"""Register Munim's WhatsApp message templates with Meta (one time, then wait for approval).

    python -m munim.wa_templates show        # print the payloads
    python -m munim.wa_templates register    # submit all languages
    python -m munim.wa_templates status      # approval status per template / language

Needs WHATSAPP_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_APP_ID (for the sample PDF
that the DOCUMENT header requires, uploaded with the Resumable Upload API).
"""

from __future__ import annotations

import json
import sys
from datetime import date

import httpx

from .config import settings
from .templates import INVOICE_NAME, REMINDER_NAME, definitions

GRAPH = f"https://graph.facebook.com/{settings.wa_graph_version}"


def _sample_pdf() -> bytes:
    from .documents import statement_pdf, upi_link

    seller = {"name": settings.business_name, "gstin": settings.business_gstin, "address": settings.business_address,
              "upi": settings.business_upi}
    return statement_pdf(seller=seller, party={"name": "Sample Party", "city": "Lucknow"},
                         items=[{"ref": "INV/2026-27/0001", "date": "2026-10-01", "amount": 22420}],
                         total=22420, as_of=date(2026, 11, 29),
                         upi=upi_link(settings.business_upi, settings.business_name, 22420, "sample"))


def upload_header_sample() -> str:
    """Resumable Upload API -> header_handle ('4::...') used as the DOCUMENT header example."""
    pdf = _sample_pdf()
    session = httpx.post(f"{GRAPH}/{settings.wa_app_id}/uploads", timeout=30, params={
        "file_name": "sample.pdf", "file_length": len(pdf), "file_type": "application/pdf",
        "access_token": settings.wa_token,
    })
    session.raise_for_status()
    up = httpx.post(f"{GRAPH}/{session.json()['id']}", content=pdf, timeout=60,
                    headers={"Authorization": f"OAuth {settings.wa_token}", "file_offset": "0"})
    up.raise_for_status()
    return up.json()["h"]


def register() -> int:
    missing = [k for k, v in {"WHATSAPP_TOKEN": settings.wa_token, "WHATSAPP_BUSINESS_ACCOUNT_ID":
               settings.wa_business_account_id, "WHATSAPP_APP_ID": settings.wa_app_id}.items() if not v]
    if missing:
        print("Set " + ", ".join(missing))
        return 1
    handle = upload_header_sample()
    failures = 0
    for d in definitions():
        d["components"][0]["example"]["header_handle"] = [handle]
        r = httpx.post(f"{GRAPH}/{settings.wa_business_account_id}/message_templates", json=d, timeout=30,
                       headers={"Authorization": f"Bearer {settings.wa_token}"})
        ok = r.status_code < 400
        failures += not ok
        print(f"{'✅' if ok else '❌'} {d['name']} [{d['language']}] {r.json().get('status') if ok else r.text}")
    return 1 if failures else 0


def status() -> int:
    r = httpx.get(f"{GRAPH}/{settings.wa_business_account_id}/message_templates", timeout=30,
                  headers={"Authorization": f"Bearer {settings.wa_token}"},
                  params={"fields": "name,language,status,category", "limit": 200})
    r.raise_for_status()
    for t in r.json().get("data", []):
        if t["name"] in (INVOICE_NAME, REMINDER_NAME):
            print(f"{t['name']:<26} {t['language']:<6} {t['category']:<10} {t['status']}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "show":
        print(json.dumps(definitions(), indent=2, ensure_ascii=False))
        sys.exit(0)
    sys.exit({"register": register, "status": status}[cmd]())
