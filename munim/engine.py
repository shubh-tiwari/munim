"""Deterministic bookkeeping. Every number the owner sees comes from here, never from the LLM.

A plan runs inside one SQLite transaction: if any action fails (unknown item,
not enough stock, ambiguous party...) nothing is written. `dry_run=True` runs
the same code and rolls back, which gives exact totals for the approval message.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from . import reports
from .config import Settings
from .db import open_debits, party_balance
from .documents import eway_bill_payload, invoice_pdf, statement_pdf, upi_link
from .matching import match
from .money import D, inr, r2
from .schemas import Action, Plan
from .templates import TemplateMsg, invoice_msg, reminder_msg


class ActionError(Exception):
    """A problem the owner can fix by rephrasing (shown to them as-is)."""


@dataclass
class OutMsg:
    """A WhatsApp message to a party. Always an approved template, so it works outside the 24h window."""
    to: str
    template: TemplateMsg

    @property
    def text(self) -> str:
        return self.template.text

    @property
    def attachments(self) -> list[Path]:
        return [self.template.header_document] if self.template.header_document else []


@dataclass
class Result:
    lines: list[str] = field(default_factory=list)       # shown to the owner
    warnings: list[str] = field(default_factory=list)    # shown, and block auto-approve
    errors: list[str] = field(default_factory=list)      # abort the whole plan
    outbox: list[OutMsg] = field(default_factory=list)   # WhatsApps to parties
    attachments: list[Path] = field(default_factory=list)  # files for the owner (PDFs, charts)
    files: dict[Path, bytes | str] = field(default_factory=dict)
    value: Decimal = Decimal(0)                           # money moved, for auto-approve
    voice_text: str | None = None                         # spoken summary, for a voice-note reply

    @property
    def ok(self) -> bool:
        return not self.errors


def _qty(q: float) -> str:
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


class Engine:
    def __init__(self, conn: sqlite3.Connection, settings: Settings, today: date | None = None,
                 make_pdfs: bool = True):
        self.conn = conn
        self.s = settings
        self.today = today or date.today()
        self.make_pdfs = make_pdfs
        self.dry_run = False

    # ---------- public ----------

    def run(self, plan: Plan, dry_run: bool) -> Result:
        self.dry_run = dry_run
        res = Result()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for action in plan.actions:
                try:
                    getattr(self, f"_{action.type}")(action, res)
                except ActionError as e:
                    res.errors.append(str(e))
            self.conn.execute("ROLLBACK" if dry_run or res.errors else "COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        if dry_run or res.errors:
            res.outbox.clear()
            res.files.clear()
            res.attachments.clear()
        else:
            for path, content in res.files.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    path.write_bytes(content)
                else:
                    path.write_text(content, encoding="utf-8")
        return res

    # ---------- lookups ----------

    def _party(self, name: str | None, create_as: str | None = None, res: Result | None = None) -> sqlite3.Row:
        if not name:
            raise ActionError("Kaunsi party? Naam batao.")
        rows = self.conn.execute("SELECT * FROM parties ORDER BY name").fetchall()
        m = match(name, rows)
        if m.best is not None:
            return m.best
        if m.candidates:
            options = "\n".join(
                f"{i}. {r['name']}" + (f" ({r['city']})" if r["city"] else "") for i, r in enumerate(m.candidates, 1)
            )
            raise ActionError(f"Kaunse '{name}'?\n{options}\nNumber ya poora naam bolo.")
        if create_as is None:
            raise ActionError(f"Party '{name}' nahi mili. Naam dobara bolo ya pehle party add karo.")
        cur = self.conn.execute("INSERT INTO parties(name, kind) VALUES (?, ?)", (name.strip(), create_as))
        if res is not None:
            res.warnings.append(f"🆕 Nayi party banegi: {name.strip()} (GSTIN / phone baad mein add karo)")
        return self.conn.execute("SELECT * FROM parties WHERE id=?", (cur.lastrowid,)).fetchone()

    def _item(self, name: str) -> sqlite3.Row:
        rows = self.conn.execute("SELECT * FROM items ORDER BY name").fetchall()
        m = match(name, rows, names_of=lambda r: [r["name"], *filter(None, (a.strip() for a in r["aliases"].split(",")))])
        if m.best is not None:
            return m.best
        if m.candidates:
            raise ActionError(f"Kaunsa '{name}'? " + " / ".join(r["name"] for r in m.candidates))
        raise ActionError(f"Item '{name}' catalog mein nahi hai.")

    def _next_invoice_no(self) -> str:
        fy_start = self.today.year if self.today.month >= 4 else self.today.year - 1
        prefix = f"INV/{fy_start}-{str(fy_start + 1)[2:]}/"
        n = self.conn.execute("SELECT COUNT(*) FROM invoices WHERE number LIKE ?", (prefix + "%",)).fetchone()[0]
        return f"{prefix}{n + 1:04d}"

    @property
    def _seller(self) -> dict:
        return {"name": self.s.business_name, "gstin": self.s.business_gstin, "address": self.s.business_address,
                "pincode": self.s.business_pincode, "upi": self.s.business_upi}

    # ---------- sales ----------

    def _create_sale(self, a: Action, res: Result) -> None:
        if not a.items:
            raise ActionError("Kya bhejna hai? Item aur quantity batao.")
        party = self._party(a.party, create_as="customer", res=res)
        interstate = bool(party["state_code"]) and party["state_code"] != self.s.business_state_code

        lines, taxable_total, tax_total = [], Decimal(0), Decimal(0)
        for li in a.items:
            item = self._item(li.item)
            if li.quantity <= 0:
                raise ActionError(f"{item['name']} ki quantity galat hai.")
            if item["stock"] < li.quantity:
                raise ActionError(f"{item['name']} stock kam hai: sirf {_qty(item['stock'])} {item['unit']} bacha, "
                                  f"{_qty(li.quantity)} maange.")
            rate = D(li.rate if li.rate is not None else item["rate"])
            taxable = r2(D(li.quantity) * rate)
            tax = r2(taxable * D(item["gst_rate"]) / 100)
            taxable_total += taxable
            tax_total += tax
            lines.append({"item_id": item["id"], "name": item["name"], "hsn": item["hsn"], "unit": item["unit"],
                          "quantity": li.quantity, "rate": float(rate), "cost_rate": item["purchase_rate"],
                          "gst_rate": item["gst_rate"], "taxable": float(taxable)})

        igst = tax_total if interstate else Decimal(0)
        cgst = Decimal(0) if interstate else r2(tax_total / 2)
        sgst = Decimal(0) if interstate else tax_total - cgst
        total = taxable_total + tax_total
        due = self.today + timedelta(days=a.credit_days) if a.credit_days else None
        res.value += total

        inv_no = self._next_invoice_no()
        before = D(party_balance(self.conn, party["id"]))
        if party["credit_limit"] is not None and before + total > D(party["credit_limit"]):
            res.warnings.append(f"⚠️ {party['name']} ki credit limit {inr(party['credit_limit'])} hai — "
                                f"is bill ke baad baki {inr(before + total)} ho jayega.")
        if not party["gstin"]:
            res.warnings.append(f"ℹ️ {party['name']} ka GSTIN nahi hai — unregistered (B2C) bill banega.")

        cur = self.conn.execute(
            "INSERT INTO invoices(number, party_id, date, due_date, taxable, cgst, sgst, igst, total)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (inv_no, party["id"], self.today.isoformat(), due.isoformat() if due else None,
             float(taxable_total), float(cgst), float(sgst), float(igst), float(total)),
        )
        invoice_id = cur.lastrowid
        for l in lines:
            self.conn.execute(
                "INSERT INTO invoice_lines(invoice_id, item_id, quantity, rate, cost_rate, gst_rate, taxable)"
                " VALUES (?,?,?,?,?,?,?)",
                (invoice_id, l["item_id"], l["quantity"], l["rate"], l["cost_rate"], l["gst_rate"], l["taxable"]),
            )
            self.conn.execute("UPDATE items SET stock = stock - ? WHERE id=?", (l["quantity"], l["item_id"]))
            self.conn.execute("INSERT INTO stock_moves(item_id, date, quantity, reference) VALUES (?,?,?,?)",
                              (l["item_id"], self.today.isoformat(), -l["quantity"], inv_no))
        self.conn.execute(
            "INSERT INTO ledger(party_id, date, debit, narration, invoice_id) VALUES (?,?,?,?,?)",
            (party["id"], self.today.isoformat(), float(total), f"Sale {inv_no}", invoice_id),
        )
        self._tally("sale", invoice_id)

        receipt = [f"🧾 *{inv_no}* — {party['name']}"]
        receipt += [f"• {_qty(l['quantity'])} {l['unit']} {l['name']} @ {inr(l['rate'])} = {inr(l['taxable'])}"
                    for l in lines]
        receipt.append(f"GST: IGST {inr(igst)}" if interstate else f"GST: CGST {inr(cgst)} + SGST {inr(sgst)}")
        receipt.append(f"*Total: {inr(total)}*" + (f" | {a.credit_days} din udhaar (due {due:%d %b})" if due else ""))
        res.lines.append("\n".join(receipt))

        totals = {"taxable": float(taxable_total), "cgst": float(cgst), "sgst": float(sgst),
                  "igst": float(igst), "total": float(total)}
        link = upi_link(self.s.business_upi, self.s.business_name, total, inv_no)
        pdf_path = None
        if self.make_pdfs and not self.dry_run:
            pdf_path = self.s.data_dir / "invoices" / f"{inv_no.replace('/', '-')}.pdf"
            res.files[pdf_path] = invoice_pdf(
                invoice={**totals, "number": inv_no, "date_display": f"{self.today:%d %b %Y}",
                         "due_display": f"{due:%d %b %Y}" if due else None},
                seller=self._seller, buyer=dict(party), lines=lines, upi=link,
            )
            res.attachments.append(pdf_path)
            self.conn.execute("UPDATE invoices SET pdf_path=? WHERE id=?", (str(pdf_path), invoice_id))

        # E-way bill: when asked, or mandatory above the threshold
        must = total > D(self.s.eway_threshold)
        if a.generate_eway_bill or must:
            payload = eway_bill_payload(
                invoice_no=inv_no, invoice_date=self.today.strftime("%d/%m/%Y"), seller=self._seller,
                buyer=dict(party), lines=lines, totals=totals, vehicle_number=a.vehicle_number,
            )
            path = self.s.data_dir / "eway" / f"{inv_no.replace('/', '-')}.json"
            res.files[path] = json.dumps(payload, indent=2, ensure_ascii=False)
            self.conn.execute("UPDATE invoices SET eway_bill_path=? WHERE id=?", (str(path), invoice_id))
            why = f" ({inr(self.s.eway_threshold)} se upar, zaroori hai)" if must and not a.generate_eway_bill else ""
            res.lines.append(f"🚚 E-way bill draft ready{why}" + ("" if a.vehicle_number else " — gaadi number bhejo Part-B ke liye"))

        if a.send_payment_link:
            self._message_party(party, res, what="Bill PDF + payment link", template=invoice_msg(
                party["language"], party["name"], self.s.business_name, inv_no, inr(total),
                f"{due:%d %b %Y}" if due else None, link, pdf_path,
            ))

    # ---------- receivables ----------

    def _record_payment(self, a: Action, res: Result) -> None:
        party = self._party(a.party)
        if not a.amount or a.amount <= 0:
            raise ActionError("Kitna payment aaya? Amount batao.")
        amount = r2(a.amount)
        before = D(party_balance(self.conn, party["id"]))
        if amount > before:
            res.warnings.append(f"ℹ️ {party['name']} ka baki sirf {inr(before)} tha — {inr(amount - before)} advance jama hoga.")
        mode = (a.payment_mode or "").strip().lower() or "cash"
        cur = self.conn.execute("INSERT INTO ledger(party_id, date, credit, narration) VALUES (?,?,?,?)",
                                (party["id"], self.today.isoformat(), float(amount), f"Payment received ({mode})"))
        self._tally("receipt", cur.lastrowid)
        res.value += amount
        res.lines.append(f"💰 {party['name']} se {inr(amount)} ({mode}) jama. Baki: {inr(before - amount)}")

    def _send_reminder(self, a: Action, res: Result) -> None:
        min_days = a.overdue_days or 0
        if a.party:
            parties = [self._party(a.party)]
        elif a.overdue_days is not None:
            parties = self.conn.execute("SELECT * FROM parties WHERE kind='customer' ORDER BY name").fetchall()
        else:
            raise ActionError("Kisko reminder bhejna hai? Party ka naam ya kitne din se pending, batao.")

        sent, summary, total = 0, [], Decimal(0)
        for party in parties:
            overdue = [d for d in open_debits(self.conn, party["id"])
                       if (self.today - date.fromisoformat(d["date"])).days >= min_days]
            if not overdue:
                if a.party:
                    res.lines.append(f"✅ {party['name']} ka {'koi' if not min_days else f'{min_days} din se purana'} "
                                     f"balance baki nahi, reminder nahi bheja.")
                continue
            amount = sum((D(d["amount"]) for d in overdue), Decimal(0))
            total += amount
            bills = "; ".join(f"{d['ref']} {inr(d['amount'])} ({date.fromisoformat(d['date']):%d %b})"
                              for d in overdue)
            link = upi_link(self.s.business_upi, self.s.business_name, amount, f"Dues {party['name']}"[:50])
            statement = None
            if party["phone"] and self.make_pdfs and not self.dry_run:
                statement = self.s.data_dir / "statements" / f"{party['id']}-{self.today:%Y%m%d}.pdf"
                res.files[statement] = statement_pdf(seller=self._seller, party=dict(party), items=overdue,
                                                     total=amount, as_of=self.today, upi=link)
            msg = reminder_msg(party["language"], party["name"], self.s.business_name, inr(amount), bills, link,
                               statement)
            if party["phone"]:
                res.outbox.append(OutMsg(to=party["phone"], template=msg))
                summary.append(f"• {party['name']}: {inr(amount)} ({len(overdue)} bill, {party['language']})")
                sent += 1
            else:
                summary.append(f"• ⚠️ {party['name']}: {inr(amount)} — phone number nahi hai")
        res.value += total
        if summary:
            scope = f"{min_days}+ din purane" if min_days else "pending"
            res.lines.append(f"📤 Reminder ({scope}) — {sent} party ko, total {inr(total)}:\n" + "\n".join(summary))
        elif not a.party:
            res.lines.append(f"✅ Kisi ka {min_days} din se purana payment pending nahi hai.")

    # ---------- inward ----------

    def _record_purchase(self, a: Action, res: Result) -> None:
        if not a.items:
            raise ActionError("Bill mein items nahi mile. Saaf photo bhejo.")
        party = self._party(a.party, create_as="supplier", res=res)
        if a.bill_number and self.conn.execute(
            "SELECT 1 FROM purchases WHERE party_id=? AND bill_number=?", (party["id"], a.bill_number)
        ).fetchone():
            raise ActionError(f"{party['name']} ka bill {a.bill_number} pehle se entry hai.")

        lines, taxable_total, tax_total = [], Decimal(0), Decimal(0)
        for li in a.items:
            item = self._item(li.item)
            if li.quantity <= 0:
                raise ActionError(f"{item['name']} ki quantity galat hai.")
            if li.rate is None and item["purchase_rate"] is None:
                raise ActionError(f"{item['name']} ka rate bill pe nahi dikha.")
            rate = D(li.rate if li.rate is not None else item["purchase_rate"])
            taxable = r2(D(li.quantity) * rate)
            tax_total += r2(taxable * D(item["gst_rate"]) / 100)
            taxable_total += taxable
            agreed = item["purchase_rate"]
            if agreed is not None and rate > D(agreed):
                extra = r2((rate - D(agreed)) * D(li.quantity))
                pct = (rate - D(agreed)) / D(agreed) * 100
                res.warnings.append(f"⚠️ {item['name']}: agreed rate {inr(agreed)}, bill pe {inr(rate)} "
                                    f"(+{pct:.1f}%) — {inr(extra)} zyada charge kiya")
            lines.append((item, li, rate, taxable))

        total = taxable_total + tax_total
        if a.bill_total is not None and abs(D(a.bill_total) - total) > 1:
            res.warnings.append(f"⚠️ Bill pe total {inr(a.bill_total)} likha hai, hisaab se {inr(total)} banta hai "
                                f"(fark {inr(D(a.bill_total) - total)}).")
        res.value += total

        cur = self.conn.execute(
            "INSERT INTO purchases(party_id, bill_number, date, taxable, tax, total) VALUES (?,?,?,?,?,?)",
            (party["id"], a.bill_number, self.today.isoformat(), float(taxable_total), float(tax_total), float(total)),
        )
        ref = f"Purchase {a.bill_number or '#' + str(cur.lastrowid)}"
        for item, li, rate, taxable in lines:
            self.conn.execute(
                "INSERT INTO purchase_lines(purchase_id, item_id, quantity, rate, batch) VALUES (?,?,?,?,?)",
                (cur.lastrowid, item["id"], li.quantity, float(rate), li.batch),
            )
            self.conn.execute("UPDATE items SET stock = stock + ? WHERE id=?", (li.quantity, item["id"]))
            self.conn.execute("INSERT INTO stock_moves(item_id, date, quantity, reference) VALUES (?,?,?,?)",
                              (item["id"], self.today.isoformat(), li.quantity, ref))
        self.conn.execute("INSERT INTO ledger(party_id, date, credit, narration) VALUES (?,?,?,?)",
                          (party["id"], self.today.isoformat(), float(total), ref))
        self._tally("purchase", cur.lastrowid)

        out = [f"📥 *Purchase* — {party['name']}" + (f" (bill {a.bill_number})" if a.bill_number else "")]
        out += [f"• {_qty(li.quantity)} {item['unit']} {item['name']} @ {inr(rate)} = {inr(taxable)}"
                + (f" [batch {li.batch}]" if li.batch else "") for item, li, rate, taxable in lines]
        out.append(f"GST: {inr(tax_total)} | *Total: {inr(total)}* (supplier ko dena hai)")
        res.lines.append("\n".join(out))

    def _add_stock(self, a: Action, res: Result) -> None:
        if not a.items:
            raise ActionError("Kaunsa item aur kitna stock aaya?")
        for li in a.items:
            item = self._item(li.item)
            if li.quantity <= 0:
                raise ActionError(f"{item['name']} ki quantity galat hai.")
            self.conn.execute("UPDATE items SET stock = stock + ? WHERE id=?", (li.quantity, item["id"]))
            self.conn.execute("INSERT INTO stock_moves(item_id, date, quantity, reference) VALUES (?,?,?,?)",
                              (item["id"], self.today.isoformat(), li.quantity, "Stock adjustment"))
            res.lines.append(f"📦 {item['name']}: +{_qty(li.quantity)} {item['unit']} → ab "
                             f"{_qty(item['stock'] + li.quantity)} {item['unit']}")

    def _record_expense(self, a: Action, res: Result) -> None:
        if not a.amount or a.amount <= 0:
            raise ActionError("Kitne ka kharcha hua? Amount batao.")
        amount = r2(a.amount)
        category = a.expense_category or "other"
        mode = (a.payment_mode or "").strip().lower() or "cash"
        cur = self.conn.execute("INSERT INTO expenses(date, category, amount, mode, note) VALUES (?,?,?,?,?)",
                                (self.today.isoformat(), category, float(amount), mode, a.note))
        self._tally("expense", cur.lastrowid)
        res.value += amount
        res.lines.append(f"💸 Kharcha: {inr(amount)} — {reports.EXPENSE_LABELS.get(category, category)} ({mode})"
                         + (f" · {a.note}" if a.note else ""))

    # ---------- read-only ----------

    def _check_balance(self, a: Action, res: Result) -> None:
        if a.party:
            party = self._party(a.party)
            bal = party_balance(self.conn, party["id"])
            label = "ka baki" if bal >= 0 else "ko humein dena hai"
            res.lines.append(f"📒 {party['name']} {label}: *{inr(abs(bal))}*")
            return
        rows = self.conn.execute(
            "SELECT p.name, SUM(l.debit) - SUM(l.credit) AS bal FROM ledger l JOIN parties p ON p.id = l.party_id"
            " GROUP BY p.id HAVING bal > 0.005 ORDER BY bal DESC LIMIT 5"
        ).fetchall()
        if not rows:
            res.lines.append("📒 Kisi ka balance baki nahi.")
            return
        res.lines.append("📒 Sabse zyada baki:\n" + "\n".join(f"• {r['name']}: {inr(r['bal'])}" for r in rows))

    def _check_stock(self, a: Action, res: Result) -> None:
        rows = [self._item(li.item) for li in a.items] if a.items else \
            self.conn.execute("SELECT * FROM items ORDER BY name").fetchall()
        res.lines.append("📦 Stock:\n" + "\n".join(f"• {r['name']}: {_qty(r['stock'])} {r['unit']}" for r in rows))

    def _business_summary(self, a: Action, res: Result) -> None:
        text, chart, spoken = reports.summary(self.conn, a.period or "this_month", self.today, self.s.dead_stock_days)
        res.lines.append(text)
        res.voice_text = spoken
        if chart:
            path = self.s.data_dir / "reports" / f"summary-{a.period or 'this_month'}-{self.today:%Y%m%d}.png"
            res.files[path] = chart
            res.attachments.append(path)

    # ---------- helpers ----------

    def _tally(self, kind: str, ref_id: int) -> None:
        """Queue a voucher for TallyPrime. Same transaction, so drafts and failures never reach Tally."""
        self.conn.execute("INSERT INTO tally_queue(kind, ref_id) VALUES (?, ?)", (kind, ref_id))

    def _message_party(self, party: sqlite3.Row, res: Result, what: str, template: TemplateMsg) -> None:
        if party["phone"]:
            res.outbox.append(OutMsg(to=party["phone"], template=template))
            res.lines.append(f"📤 {what} → {party['name']} (+{party['phone']})")
        else:
            res.warnings.append(f"⚠️ {party['name']} ka phone number nahi hai — {what} nahi bhej paayenge.")
