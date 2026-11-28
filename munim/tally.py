"""TallyPrime sync: approved entries -> Tally vouchers over XML/HTTP (Tally's built-in server, port 9000).

Every committed sale / receipt / purchase / expense is queued in `tally_queue` inside the same
transaction, so drafts and failed plans never reach Tally. This module turns queue rows into
Tally XML and pushes them.

Run it on the shop's PC (where Tally is open, with F1 > Settings > Connectivity > "TallyPrime acts
as Server" enabled on port 9000):

    python -m munim.tally setup                         # one time: create GST / expense ledgers
    python -m munim.tally sync                          # push pending vouchers (local munim.db)
    python -m munim.tally sync --server https://munim.example.com --token $TALLY_SYNC_TOKEN
                                                        # desktop agent pulling from the cloud bot
    python -m munim.tally export vouchers.xml           # file for Gateway > Import > Vouchers

Vouchers are posted in Accounting Voucher View (ledger amounts, no stock items). Item-level
inventory vouchers need Tally stock items whose names match the catalog exactly; add them later.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date
from xml.sax.saxutils import escape

import httpx

from .config import Settings, settings
from .db import connect

STATE_NAMES = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "18": "Assam",
    "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "32": "Kerala", "33": "Tamil Nadu",
    "36": "Telangana", "37": "Andhra Pradesh",
}

TAX_LEDGERS = {
    "out_cgst": os.getenv("TALLY_OUTPUT_CGST", "Output CGST"), "out_sgst": os.getenv("TALLY_OUTPUT_SGST", "Output SGST"),
    "out_igst": os.getenv("TALLY_OUTPUT_IGST", "Output IGST"), "in_cgst": os.getenv("TALLY_INPUT_CGST", "Input CGST"),
    "in_sgst": os.getenv("TALLY_INPUT_SGST", "Input SGST"), "in_igst": os.getenv("TALLY_INPUT_IGST", "Input IGST"),
}

EXPENSE_LEDGERS = {
    "rent": "Rent", "salary": "Salary", "transport": "Freight & Transport", "fuel": "Fuel Expenses",
    "electricity": "Electricity Charges", "phone_internet": "Telephone & Internet", "loading_labour": "Loading & Labour",
    "repairs": "Repairs & Maintenance", "office": "Office Expenses", "tea_snacks": "Staff Welfare",
    "bank_charges": "Bank Charges", "other": "Miscellaneous Expenses",
}


# ---------- XML ----------

def _t(tag: str, value) -> str:
    return f"<{tag}>{escape(str(value))}</{tag}>"


def _amt(x: float) -> str:
    return f"{x:.2f}"


def envelope(report: str, body: str, company: str = "") -> str:
    static = f"<STATICVARIABLES>{_t('SVCURRENTCOMPANY', company)}</STATICVARIABLES>" if company else ""
    return (
        "<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA>"
        f"<REQUESTDESC><REPORTNAME>{report}</REPORTNAME>{static}</REQUESTDESC>"
        f'<REQUESTDATA><TALLYMESSAGE xmlns:UDF="TallyUDF">{body}</TALLYMESSAGE></REQUESTDATA>'
        "</IMPORTDATA></BODY></ENVELOPE>"
    )


def ledger_master(name: str, parent: str, gstin: str | None = None, state_code: str | None = None,
                  billwise: bool = False) -> str:
    parts = [f'<LEDGER NAME="{escape(name)}">', f"<NAME.LIST>{_t('NAME', name)}</NAME.LIST>", _t("PARENT", parent)]
    if billwise:
        parts.append(_t("ISBILLWISEON", "Yes"))
    if gstin:
        parts += [_t("PARTYGSTIN", gstin), _t("GSTREGISTRATIONTYPE", "Regular")]
    if state_code and state_code in STATE_NAMES:
        parts.append(_t("LEDSTATENAME", STATE_NAMES[state_code]))
    parts.append("</LEDGER>")
    return "".join(parts)


@dataclass
class Entry:
    ledger: str
    amount: float          # + debit, - credit (our convention)
    bill: tuple[str, str] | None = None   # (bill name, "New Ref" | "On Account")

    def xml(self) -> str:
        # Tally: debit -> ISDEEMEDPOSITIVE Yes with a negative AMOUNT; credit -> No with a positive AMOUNT.
        debit = self.amount > 0
        amount = _amt(-self.amount)
        bill = ""
        if self.bill:
            bill = (f"<BILLALLOCATIONS.LIST>{_t('NAME', self.bill[0])}{_t('BILLTYPE', self.bill[1])}"
                    f"{_t('AMOUNT', amount)}</BILLALLOCATIONS.LIST>")
        return (f"<ALLLEDGERENTRIES.LIST>{_t('LEDGERNAME', self.ledger)}"
                f"{_t('ISDEEMEDPOSITIVE', 'Yes' if debit else 'No')}{_t('AMOUNT', amount)}{bill}</ALLLEDGERENTRIES.LIST>")


def voucher(vtype: str, number: str, day: str, party: str | None, narration: str, entries: list[Entry],
            reference: str | None = None) -> str:
    total = round(sum(e.amount for e in entries), 2)
    if abs(total) > 0.005:
        raise ValueError(f"voucher {number} does not balance: {total}")
    head = [
        f'<VOUCHER VCHTYPE="{vtype}" ACTION="Create" OBJVIEW="Accounting Voucher View">',
        _t("DATE", date.fromisoformat(day).strftime("%Y%m%d")), _t("VOUCHERTYPENAME", vtype),
        _t("VOUCHERNUMBER", number), _t("NARRATION", narration),
        _t("PERSISTEDVIEW", "Accounting Voucher View"), _t("ISINVOICE", "No"),
    ]
    if party:
        head.append(_t("PARTYLEDGERNAME", party))
    if reference:
        head.append(_t("REFERENCE", reference))
    return "".join(head) + "".join(e.xml() for e in entries) + "</VOUCHER>"


# ---------- queue row -> XML ----------

def build(conn: sqlite3.Connection, s: Settings, kind: str, ref_id: int) -> tuple[str, dict | None]:
    """Returns (voucher XML, party row dict or None) for one queue row."""
    q = lambda sql: conn.execute(sql, (ref_id,)).fetchone()  # noqa: E731
    if kind == "sale":
        inv = q("SELECT i.*, p.name AS party, p.id AS pid FROM invoices i JOIN parties p ON p.id=i.party_id WHERE i.id=?")
        entries = [Entry(inv["party"], inv["total"], (inv["number"], "New Ref")),
                   Entry(s.tally_sales_ledger, -inv["taxable"])]
        for key, col in (("out_cgst", "cgst"), ("out_sgst", "sgst"), ("out_igst", "igst")):
            if inv[col]:
                entries.append(Entry(TAX_LEDGERS[key], -inv[col]))
        xml = voucher("Sales", inv["number"], inv["date"], inv["party"], f"Munim sale {inv['number']}", entries)
        return xml, _party(conn, inv["pid"])
    if kind == "receipt":
        row = q("SELECT l.*, p.name AS party FROM ledger l JOIN parties p ON p.id=l.party_id WHERE l.id=?")
        cash = "cash" in row["narration"].lower()
        entries = [Entry(s.tally_cash_ledger if cash else s.tally_bank_ledger, row["credit"]),
                   Entry(row["party"], -row["credit"], ("On Account", "On Account"))]
        xml = voucher("Receipt", f"RCPT-{ref_id}", row["date"], row["party"], row["narration"], entries)
        return xml, _party(conn, row["party_id"])
    if kind == "purchase":
        pur = q("SELECT pu.*, p.name AS party, p.state_code FROM purchases pu JOIN parties p ON p.id=pu.party_id WHERE pu.id=?")
        interstate = bool(pur["state_code"]) and pur["state_code"] != s.business_state_code
        entries = [Entry(s.tally_purchase_ledger, pur["taxable"])]
        if interstate:
            entries.append(Entry(TAX_LEDGERS["in_igst"], pur["tax"]))
        else:
            half = round(pur["tax"] / 2, 2)
            entries += [Entry(TAX_LEDGERS["in_cgst"], half), Entry(TAX_LEDGERS["in_sgst"], round(pur["tax"] - half, 2))]
        bill = pur["bill_number"] or f"PUR-{ref_id}"
        entries.append(Entry(pur["party"], -pur["total"], (bill, "New Ref")))
        xml = voucher("Purchase", f"PUR-{ref_id}", pur["date"], pur["party"], f"Munim purchase, bill {bill}",
                      entries, reference=bill)
        return xml, _party(conn, pur["party_id"])
    if kind == "expense":
        ex = q("SELECT * FROM expenses WHERE id=?")
        cash = ex["mode"] == "cash"
        entries = [Entry(EXPENSE_LEDGERS.get(ex["category"], EXPENSE_LEDGERS["other"]), ex["amount"]),
                   Entry(s.tally_cash_ledger if cash else s.tally_bank_ledger, -ex["amount"])]
        xml = voucher("Payment", f"EXP-{ref_id}", ex["date"], None, ex["note"] or ex["category"], entries)
        return xml, None
    raise ValueError(f"unknown queue kind {kind}")


def _party(conn: sqlite3.Connection, party_id: int) -> dict:
    return dict(conn.execute("SELECT * FROM parties WHERE id=?", (party_id,)).fetchone())


def party_master(p: dict) -> str:
    parent = "Sundry Creditors" if p["kind"] == "supplier" else "Sundry Debtors"
    return ledger_master(p["name"], parent, p.get("gstin"), p.get("state_code"), billwise=True)


def base_masters(s: Settings) -> str:
    """Ledgers the vouchers post to. Cash exists in every Tally company already."""
    ms = [ledger_master(s.tally_sales_ledger, "Sales Accounts"), ledger_master(s.tally_purchase_ledger, "Purchase Accounts"),
          ledger_master(s.tally_bank_ledger, "Bank Accounts")]
    ms += [ledger_master(name, "Duties & Taxes") for name in TAX_LEDGERS.values()]
    ms += [ledger_master(name, "Indirect Expenses") for name in sorted(set(EXPENSE_LEDGERS.values()))]
    return "".join(ms)


# ---------- talking to Tally ----------

@dataclass
class TallyResult:
    created: int = 0
    altered: int = 0
    errors: int = 0
    messages: list[str] | None = None

    @property
    def ok(self) -> bool:
        return self.errors == 0 and (self.created + self.altered) > 0


def parse_response(text: str) -> TallyResult:
    num = lambda tag: int(m.group(1)) if (m := re.search(rf"<{tag}>\s*(\d+)\s*</{tag}>", text)) else 0  # noqa: E731
    msgs = [re.sub(r"\s+", " ", m).strip() for m in re.findall(r"<LINEERROR>(.*?)</LINEERROR>", text, re.S)]
    errors = num("ERRORS") or (1 if msgs else 0)
    return TallyResult(num("CREATED"), num("ALTERED"), errors, msgs)


def post(xml: str, url: str, client: httpx.Client | None = None) -> TallyResult:
    c = client or httpx.Client(timeout=30)
    r = c.post(url, content=xml.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8"})
    r.raise_for_status()
    return parse_response(r.text)


# ---------- queue access (local DB, or the cloud bot's /tally API) ----------

def pending_jobs(conn: sqlite3.Connection, s: Settings, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM tally_queue WHERE status='pending' OR (status='failed' AND attempts < 5) ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    known = {r[0] for r in conn.execute("SELECT party_id FROM tally_ledgers")}
    jobs = []
    for r in rows:
        xml, party = build(conn, s, r["kind"], r["ref_id"])
        master = None
        if party and party["id"] not in known:
            master = party_master(party)
        jobs.append({"id": r["id"], "kind": r["kind"], "voucher": xml, "master": master,
                     "party_id": party["id"] if party else None})
    return jobs


def ack(conn: sqlite3.Connection, job_id: int, ok: bool, error: str | None = None, party_id: int | None = None) -> None:
    if ok:
        conn.execute("UPDATE tally_queue SET status='synced', error=NULL, synced_at=datetime('now') WHERE id=?", (job_id,))
        if party_id:
            conn.execute("INSERT OR IGNORE INTO tally_ledgers(party_id) VALUES (?)", (party_id,))
    else:
        conn.execute("UPDATE tally_queue SET status='failed', error=?, attempts=attempts+1 WHERE id=?", (error, job_id))


def run_jobs(jobs: list[dict], tally_url: str, company: str, on_ack, client: httpx.Client | None = None) -> tuple[int, int]:
    done = failed = 0
    created_parties: set[int] = set()   # a party with several vouchers in one batch needs its ledger once
    for job in jobs:
        try:
            if job["master"] and job["party_id"] not in created_parties:
                m = post(envelope("All Masters", job["master"], company), tally_url, client)
                if m.errors:
                    raise RuntimeError("ledger: " + "; ".join(m.messages or ["error"]))
                created_parties.add(job["party_id"])
            res = post(envelope("Vouchers", job["voucher"], company), tally_url, client)
            if not res.ok:
                raise RuntimeError("; ".join(res.messages or ["Tally did not create the voucher"]))
            on_ack(job["id"], True, None, job["party_id"])
            done += 1
        except (httpx.HTTPError, RuntimeError) as e:
            on_ack(job["id"], False, str(e)[:500], None)
            failed += 1
    return done, failed


# ---------- CLI ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="munim.tally")
    ap.add_argument("command", choices=["setup", "sync", "export", "status"])
    ap.add_argument("path", nargs="?", help="output file for export")
    ap.add_argument("--tally", default=settings.tally_url, help="Tally HTTP server, default %(default)s")
    ap.add_argument("--company", default=settings.tally_company)
    ap.add_argument("--server", help="cloud Munim URL; pull jobs over HTTPS instead of reading munim.db")
    ap.add_argument("--token", default=os.getenv("TALLY_SYNC_TOKEN", ""))
    args = ap.parse_args(argv)

    if args.command == "setup":
        res = post(envelope("All Masters", base_masters(settings), args.company), args.tally)
        print(f"Ledgers created {res.created}, altered {res.altered}, errors {res.errors} {res.messages or ''}")
        return 0 if not res.errors else 1

    if args.server:
        headers = {"Authorization": f"Bearer {args.token}"}
        cloud = httpx.Client(base_url=args.server, headers=headers, timeout=30)
        jobs = cloud.get("/tally/jobs").raise_for_status().json()
        on_ack = lambda i, ok, err, pid: cloud.post("/tally/ack", json={"id": i, "ok": ok, "error": err, "party_id": pid}).raise_for_status()  # noqa: E731
    else:
        conn = connect(settings.db_path)
        jobs = pending_jobs(conn, settings)
        on_ack = lambda i, ok, err, pid: ack(conn, i, ok, err, pid)  # noqa: E731

    if args.command == "status":
        print(f"{len(jobs)} vouchers waiting for Tally")
        return 0
    if args.command == "export":
        stem = (args.path or "munim-tally").removesuffix(".xml")
        masters = base_masters(settings) + "".join(j["master"] for j in jobs if j["master"])
        with open(f"{stem}-masters.xml", "w", encoding="utf-8") as f:
            f.write(envelope("All Masters", masters, args.company))
        with open(f"{stem}-vouchers.xml", "w", encoding="utf-8") as f:
            f.write(envelope("Vouchers", "".join(j["voucher"] for j in jobs), args.company))
        print(f"Wrote {stem}-masters.xml and {stem}-vouchers.xml ({len(jobs)} vouchers). "
              "In Tally: Import > Masters first, then Import > Vouchers.")
        return 0

    done, failed = run_jobs(jobs, args.tally, args.company, on_ack)
    print(f"Tally sync: {done} posted, {failed} failed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
