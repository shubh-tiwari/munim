"""Outputs that leave the system: UPI links/QR, GST invoice PDFs, e-way bill payloads."""

from __future__ import annotations

import base64
import html
import io
from urllib.parse import quote, urlencode

from .money import amount_in_words, inr


def upi_link(vpa: str, payee_name: str, amount, note: str) -> str:
    """UPI deep link (NPCI spec). Opens GPay / PhonePe / Paytm with the amount filled in."""
    params = {"pa": vpa, "pn": payee_name, "am": f"{float(amount):.2f}", "cu": "INR", "tn": note[:50]}
    return "upi://pay?" + urlencode(params, quote_via=quote)


def qr_data_uri(text: str) -> str:
    import qrcode

    buf = io.BytesIO()
    qrcode.make(text, box_size=6, border=1).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def invoice_pdf(*, invoice: dict, seller: dict, buyer: dict, lines: list[dict], upi: str) -> bytes:
    """GST tax invoice as PDF (WeasyPrint), with a UPI QR for the exact amount."""
    from weasyprint import HTML

    e = html.escape
    interstate = invoice["igst"] > 0
    rows = "".join(
        f"<tr><td>{i}</td><td>{e(l['name'])}</td><td>{e(l['hsn'])}</td>"
        f"<td class=r>{l['quantity']:g} {e(l['unit'])}</td><td class=r>{inr(l['rate'])}</td>"
        f"<td class=r>{l['gst_rate']:g}%</td><td class=r>{inr(l['taxable'])}</td></tr>"
        for i, l in enumerate(lines, 1)
    )
    tax_rows = (
        f"<tr><td>IGST</td><td class=r>{inr(invoice['igst'])}</td></tr>" if interstate else
        f"<tr><td>CGST</td><td class=r>{inr(invoice['cgst'])}</td></tr>"
        f"<tr><td>SGST</td><td class=r>{inr(invoice['sgst'])}</td></tr>"
    )
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
      @page {{ size: A4; margin: 14mm }}
      body {{ font-family: 'Noto Sans', 'Helvetica', sans-serif; font-size: 10pt; color: #1a1a1a }}
      h1 {{ font-size: 15pt; margin: 0 }} .muted {{ color: #666 }}
      .head {{ display: flex; justify-content: space-between; border-bottom: 2px solid #1a1a1a; padding-bottom: 8px }}
      .parties {{ display: flex; gap: 24px; margin: 12px 0 }} .parties > div {{ flex: 1 }}
      table {{ width: 100%; border-collapse: collapse }}
      .items th, .items td {{ border-bottom: 1px solid #ddd; padding: 5px 4px; text-align: left }}
      .items th {{ background: #f3f3f3 }} .r {{ text-align: right !important }}
      .foot {{ display: flex; justify-content: space-between; margin-top: 14px }}
      .totals {{ width: 45% }} .totals td {{ padding: 3px 4px }}
      .grand td {{ border-top: 2px solid #1a1a1a; font-weight: bold; font-size: 12pt }}
      .qr {{ text-align: center; font-size: 8.5pt }} .qr img {{ width: 120px }}
    </style></head><body>
      <div class="head">
        <div><h1>{e(seller['name'])}</h1><div class="muted">{e(seller['address'])}</div>
             <div>GSTIN: <b>{e(seller['gstin'])}</b></div></div>
        <div class="r"><h1>TAX INVOICE</h1><div>No: <b>{e(invoice['number'])}</b></div>
             <div>Date: {e(invoice['date_display'])}</div>
             {f"<div>Due: {e(invoice['due_display'])}</div>" if invoice.get('due_display') else ""}</div>
      </div>
      <div class="parties">
        <div><div class="muted">Bill to</div><b>{e(buyer['name'])}</b><br>{e(buyer.get('address') or '')}<br>
             GSTIN: {e(buyer.get('gstin') or 'Unregistered')}</div>
        <div><div class="muted">Place of supply</div>State code {e(buyer.get('state_code') or seller['gstin'][:2])}</div>
      </div>
      <table class="items"><tr><th>#</th><th>Item</th><th>HSN</th><th class=r>Qty</th><th class=r>Rate</th>
        <th class=r>GST</th><th class=r>Taxable</th></tr>{rows}</table>
      <div class="foot">
        <div class="qr"><img src="{qr_data_uri(upi)}"><br>Scan to pay {inr(invoice['total'])}<br>UPI: {e(seller['upi'])}</div>
        <table class="totals">
          <tr><td>Taxable value</td><td class=r>{inr(invoice['taxable'])}</td></tr>{tax_rows}
          <tr class="grand"><td>Total</td><td class=r>{inr(invoice['total'])}</td></tr>
          <tr><td colspan=2 class="muted">{amount_in_words(invoice['total'])}</td></tr>
        </table>
      </div>
      <p class="muted" style="margin-top:30px">Computer generated invoice. Generated via WhatsApp by Munim.</p>
    </body></html>"""
    return HTML(string=doc).write_pdf()


def statement_pdf(*, seller: dict, party: dict, items: list[dict], total, as_of, upi: str) -> bytes:
    """One-page statement of pending bills with a UPI QR for the full amount (sent with reminders)."""
    from weasyprint import HTML

    e = html.escape
    rows = "".join(
        f"<tr><td>{e(str(d['ref']))}</td><td>{_date(d['date']):%d %b %Y}</td><td class=r>{(as_of - _date(d['date'])).days} days</td>"
        f"<td class=r>{inr(d['amount'])}</td></tr>" for d in items
    )
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
      @page {{ size: A4; margin: 16mm }} body {{ font-family: 'Noto Sans', 'Helvetica', sans-serif; font-size: 10.5pt }}
      h1 {{ font-size: 15pt; margin: 0 }} .muted {{ color: #666 }} .r {{ text-align: right !important }}
      table {{ width: 100%; border-collapse: collapse; margin-top: 14px }}
      th, td {{ border-bottom: 1px solid #ddd; padding: 6px 4px; text-align: left }} th {{ background: #f3f3f3 }}
      .total td {{ border-top: 2px solid #1a1a1a; font-weight: bold; font-size: 12pt }}
      .qr {{ margin-top: 20px; text-align: center }} .qr img {{ width: 130px }}
    </style></head><body>
      <h1>{e(seller['name'])}</h1><div class="muted">{e(seller['address'])} · GSTIN {e(seller['gstin'])}</div>
      <h2 style="font-size:13pt;margin-top:18px">Statement of pending bills — as of {as_of:%d %b %Y}</h2>
      <div><b>{e(party['name'])}</b> {e(party.get('city') or '')}</div>
      <table><tr><th>Bill</th><th>Date</th><th class=r>Age</th><th class=r>Pending</th></tr>{rows}
        <tr class="total"><td colspan=3>Total pending</td><td class=r>{inr(total)}</td></tr></table>
      <div class="muted">{amount_in_words(total)}</div>
      <div class="qr"><img src="{qr_data_uri(upi)}"><br>Scan to pay {inr(total)} · UPI {e(seller['upi'])}</div>
    </body></html>"""
    return HTML(string=doc).write_pdf()


def _date(iso: str):
    from datetime import date

    return date.fromisoformat(iso)


def eway_bill_payload(*, invoice_no: str, invoice_date: str, seller: dict, buyer: dict, lines: list[dict],
                      totals: dict, vehicle_number: str | None, distance_km: int = 0) -> dict:
    """Part-A (+ Part-B if vehicle known) in the NIC e-way bill JSON shape.

    A draft: submitting it needs a GSP / NIC API account -- see README.
    """
    interstate = totals["igst"] > 0
    seller_state = int(seller["gstin"][:2])
    buyer_state = int(buyer["state_code"]) if buyer.get("state_code") else seller_state
    return {
        "supplyType": "O", "subSupplyType": "1", "docType": "INV",
        "docNo": invoice_no, "docDate": invoice_date,
        "fromGstin": seller["gstin"], "fromTrdName": seller["name"], "fromAddr1": seller["address"],
        "fromPincode": int(seller["pincode"]), "fromStateCode": seller_state, "actFromStateCode": seller_state,
        "toGstin": buyer.get("gstin") or "URP", "toTrdName": buyer["name"], "toAddr1": buyer.get("address") or "",
        "toPincode": int(buyer["pincode"]) if buyer.get("pincode") else 0,
        "toStateCode": buyer_state, "actToStateCode": buyer_state,
        "transactionType": 1,
        "totalValue": totals["taxable"], "cgstValue": totals["cgst"], "sgstValue": totals["sgst"],
        "igstValue": totals["igst"], "cessValue": 0, "totInvValue": totals["total"],
        "transMode": "1" if vehicle_number else "", "transDistance": str(distance_km),
        "vehicleNo": (vehicle_number or "").replace(" ", "").upper(), "vehicleType": "R" if vehicle_number else "",
        "itemList": [
            {
                "productName": l["name"], "hsnCode": int(l["hsn"]), "quantity": l["quantity"],
                "qtyUnit": _uqc(l["unit"]), "taxableAmount": l["taxable"],
                "cgstRate": 0 if interstate else l["gst_rate"] / 2,
                "sgstRate": 0 if interstate else l["gst_rate"] / 2,
                "igstRate": l["gst_rate"] if interstate else 0, "cessRate": 0,
            }
            for l in lines
        ],
    }


def _uqc(unit: str) -> str:
    """Map shop units to GST Unit Quantity Codes."""
    return {
        "bag": "BAG", "bags": "BAG", "kg": "KGS", "ton": "TON", "tonne": "TON", "pcs": "PCS", "piece": "PCS",
        "nos": "NOS", "box": "BOX", "ltr": "LTR", "litre": "LTR", "strip": "STR", "bottle": "BTL",
    }.get(unit.lower(), "OTH")
