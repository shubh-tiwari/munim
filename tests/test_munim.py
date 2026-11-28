"""Offline tests: a fake Brain stands in for Claude so the bookkeeping is checked exactly.

Seeded history (see seed.py) is replayed relative to TODAY, so every expected
number below can be derived by hand from seed.HISTORY.
"""

import json
from dataclasses import replace
from datetime import date

import pytest

from munim.agent import Munim, _confirmation
from munim.config import Settings
from munim.db import connect, party_balance
from munim.engine import Engine
from munim.money import amount_in_words, inr
from munim.seed import _act as act
from munim.seed import _plan, seed

TODAY = date(2026, 11, 29)


def plan(*actions, clarify=None):
    p = _plan(*actions)
    return p.model_copy(update={"needs_clarification": clarify is not None, "clarification_question": clarify,
                                "confirmation_text": "Theek hai:"})


def sale_line(item, qty, rate=None):
    a = act("create_sale", None, [(item, qty)])
    return a.items[0].model_copy(update={"rate": rate})


class FakeBrain:
    def __init__(self, *plans):
        self.plans = list(plans)
        self.calls = []

    def plan(self, message, context, history):
        self.calls.append((message, context, history))
        return self.plans.pop(0)

    def read_bill(self, image, media_type, caption, context, history):
        self.calls.append(("<image>", context, history))
        return self.plans.pop(0)


@pytest.fixture
def env(tmp_path):
    s = replace(Settings(), data_dir=tmp_path, owner_phones=[], auto_approve_below=0)
    conn = connect(":memory:")
    seed(conn, s, today=TODAY)
    return conn, s


def pid(conn, name):
    return conn.execute("SELECT id FROM parties WHERE name=?", (name,)).fetchone()[0]


def stock(conn, name):
    return conn.execute("SELECT stock FROM items WHERE name=?", (name,)).fetchone()[0]


def munim(conn, s, *plans, pdfs=False):
    return Munim(conn, s, brain=FakeBrain(*plans), today=TODAY, make_pdfs=pdfs)


# ---------- 1. Voice-to-invoice ----------

def test_voice_invoice_with_rate_credit_limit_and_approval(env):
    """'Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar'"""
    conn, s = env
    a = act("create_sale", "Verma Hardware", credit_days=30)
    a.items = [sale_line("primer", 20, 1450)]
    m = munim(conn, s, plan(a))
    before = party_balance(conn, pid(conn, "Verma Hardware"))
    assert before == 59288

    draft = m.handle("owner", "Verma Hardware ko 20 box primer...")
    assert draft.needs_approval and "DRAFT" in draft.to_owner
    assert "₹34,220" in draft.to_owner                              # 29,000 + 18% = 34,220
    assert "credit limit ₹75,000" in draft.to_owner and "₹93,508" in draft.to_owner
    assert stock(conn, "Asian Paints White Primer") == 40           # nothing written yet

    done = m.handle("owner", "approve")
    assert "Ho gaya" in done.to_owner and "INV/2026-27/0010" in done.to_owner
    assert stock(conn, "Asian Paints White Primer") == 20
    assert party_balance(conn, pid(conn, "Verma Hardware")) == 93508
    inv = conn.execute("SELECT * FROM invoices ORDER BY id DESC").fetchone()
    assert (inv["cgst"], inv["sgst"], inv["igst"], inv["due_date"]) == (2610, 2610, 0, "2026-12-29")


def test_pdf_invoice_sent_to_party_in_their_language(env, tmp_path):
    conn, s = env
    a = act("create_sale", "Patel Construction", [("Cement", 10)], send_payment_link=True)
    m = munim(conn, s, plan(a), pdfs=True)
    m.handle("owner", "Patel ko 10 bag cement, bill bhej do")
    done = m.handle("owner", "haan")
    [pdf] = done.attachments
    assert pdf.read_bytes()[:4] == b"%PDF"
    [msg] = done.outbox
    assert msg.to == "919800000004" and msg.text.startswith("નમસ્તે") and msg.attachments == [pdf]
    assert "upi://pay?pa=guptabm%40okaxis" in msg.text and "am=4484.00" in msg.text   # 3,800 + 18% IGST


def test_cancel_writes_nothing(env):
    conn, s = env
    m = munim(conn, s, plan(act("create_sale", "Verma Hardware", [("Cement", 10)])))
    m.handle("owner", "Verma ko 10 bag cement")
    assert "Cancel" in m.handle("owner", "nahi").to_owner
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 9


def test_insufficient_stock_rolls_back_whole_plan(env):
    conn, s = env
    p = plan(act("record_payment", "Verma Hardware", amount=5000), act("create_sale", "Verma Hardware", [("Sand", 100)]))
    res = Engine(conn, s, TODAY, make_pdfs=False).run(p, dry_run=False)
    assert not res.ok and "stock kam" in res.errors[0]
    assert party_balance(conn, pid(conn, "Verma Hardware")) == 59288     # payment rolled back too


def test_interstate_igst_and_mandatory_eway_bill(env, tmp_path):
    conn, s = env
    a = act("create_sale", "Patel Construction", vehicle_number="GJ 01 AB 1234")
    a.items = [sale_line("TMT Saria 12mm", 1000, 60)]
    res = Engine(conn, s, TODAY, make_pdfs=False).run(plan(a), dry_run=False)
    assert res.ok
    inv = conn.execute("SELECT * FROM invoices ORDER BY id DESC").fetchone()
    assert (inv["igst"], inv["cgst"], inv["total"]) == (10800, 0, 70800)
    ewb = json.loads((tmp_path / "eway" / f"{inv['number'].replace('/', '-')}.json").read_text())
    assert ewb["toStateCode"] == 24 and ewb["vehicleNo"] == "GJ01AB1234"
    assert ewb["itemList"][0]["igstRate"] == 18 and ewb["itemList"][0]["qtyUnit"] == "KGS"
    assert any("zaroori" in l for l in res.lines)


# ---------- 2. Udhaar collection ----------

def test_bulk_overdue_reminders_in_each_language(env):
    """'Jin logon ka 45 din se upar payment pending hai, unko aaj reminder bhej do'"""
    conn, s = env
    m = munim(conn, s, plan(act("send_reminder", None, overdue_days=45)))
    draft = m.handle("owner", "45 din se upar wale sabko reminder")
    assert draft.needs_approval and draft.outbox == []
    assert "₹68,868" in draft.to_owner          # 11,904 + 29,264 + 7,168 + 20,532
    assert "Raju Kirana: ₹7,168 — phone number nahi" in draft.to_owner
    assert "Verma" not in draft.to_owner         # only 33 days old

    done = m.handle("owner", "haan bhej do")
    by_phone = {o.to: o.text for o in done.outbox}
    assert set(by_phone) == {"919800000001", "919800000002", "919800000005"}
    assert "₹11,904" in by_phone["919800000001"]                  # FIFO: 26,904 bill minus 15,000 paid
    assert "26,904" not in by_phone["919800000001"]
    assert by_phone["919800000002"].startswith("नमस्ते")           # Hindi
    assert by_phone["919800000005"].startswith("வணக்கம்")          # Tamil


# ---------- 3. Photo-to-purchase ----------

def test_bill_photo_flags_overcharge_and_total_mismatch(env):
    conn, s = env
    a = act("record_purchase", "Awadh Cement Agency", bill_number="ACA/1243", bill_total=40800)
    a.items = [sale_line("Cement", 100, 345).model_copy(update={"batch": "B-2611"})]
    m = munim(conn, s, plan(a))
    draft = m.handle("owner", image=(b"jpeg", "image/jpeg"))
    assert draft.needs_approval
    assert "agreed rate ₹330, bill pe ₹345 (+4.5%) — ₹1,500 zyada" in draft.to_owner
    assert "Bill pe total ₹40,800 likha hai, hisaab se ₹40,710" in draft.to_owner
    before = stock(conn, "Cement")
    m.handle("owner", "ok")
    assert stock(conn, "Cement") == before + 100
    assert conn.execute("SELECT batch FROM purchase_lines ORDER BY id DESC").fetchone()[0] == "B-2611"


def test_duplicate_supplier_bill_rejected(env):
    conn, s = env
    a = act("record_purchase", "Awadh Cement Agency", [("Cement", 10)], bill_number="ACA/1187")
    res = Engine(conn, s, TODAY, make_pdfs=False).run(plan(a), dry_run=True)
    assert "pehle se entry" in res.errors[0]


# ---------- 4. Voice P&L ----------

def test_business_summary_margin_and_dead_stock(env):
    """'Is mahine ka net margin kitna raha aur kaunsa item dead stock pada hai?'"""
    conn, s = env
    m = munim(conn, s, plan(act("business_summary", period="this_month")))
    out = m.handle("owner", "is mahine ka margin?")
    assert not out.needs_approval
    t = out.to_owner
    assert "Bikri: *₹1,86,000*" in t and "(4 bill" in t
    assert "Gross margin: *₹25,640* (13.8%)" in t
    assert "PVC Pipe 4 inch: 120 pcs (₹43,200)" in t and "Wall Putty 40kg: 35 bag (₹22,400)" in t
    assert "Kul phansa paisa: *₹65,600*" in t
    [chart] = out.attachments
    assert chart.read_bytes()[:4] == b"\x89PNG"


# ---------- ambiguity, trust, matching ----------

def test_ambiguous_sharma_asks_which_one(env):
    conn, s = env
    m = munim(conn, s, plan(act("create_sale", "Sharma", [("Cement", 5)])))
    out = m.handle("owner", "Sharma ko 5 bag cement")
    assert "Kaunse 'Sharma'?" in out.to_owner
    assert "R.K. Sharma Hardware (Barabanki)" in out.to_owner
    assert "Shri Balaji Sharma Trading Co. (Lucknow)" in out.to_owner
    assert not out.needs_approval


def test_auto_approve_small_clean_bills_only(env):
    conn, s = env
    s = replace(s, auto_approve_below=10000)
    small = act("create_sale", "sharma trading", [("Cement", 5)])            # ₹2,242, within credit limit
    unregistered = act("create_sale", "Raju Kirana", [("Bricks", 100)])      # B2C warning -> must ask
    m = munim(conn, s, plan(small), plan(unregistered))
    assert m.handle("owner", "Sharma trading ko 5 bag").to_owner.startswith("⚡ Auto-approved")
    assert m.handle("owner", "Raju ko 100 eent").needs_approval


def test_fuzzy_names_and_aliases(env):
    conn, s = env
    e = Engine(conn, s, TODAY)
    assert e._party("sharma traders")["name"] == "Shri Balaji Sharma Trading Co."
    assert e._party("RK Sharma")["name"] == "R.K. Sharma Hardware"
    assert e._party("varma hardware")["name"] == "Verma Hardware"
    assert e._item("सरिया")["name"] == "TMT Saria 12mm"
    assert e._item("siment")["name"] == "Cement"
    assert e._item("white primer")["name"] == "Asian Paints White Primer"


def test_read_only_runs_without_approval(env):
    conn, s = env
    out = munim(conn, s, plan(act("check_balance"))).handle("owner", "kiska kitna baki hai?")
    assert "Patel Construction: ₹69,652" in out.to_owner and not out.needs_approval


def test_clarification_keeps_history(env):
    conn, s = env
    brain = FakeBrain(plan(clarify="Kitne bag?"), plan(act("create_sale", "Verma Hardware", [("Cement", 20)])))
    m = Munim(conn, s, brain=brain, today=TODAY, make_pdfs=False)
    assert m.handle("owner", "Verma ko cement bhejo").to_owner == "Kitne bag?"
    m.handle("owner", "20")
    assert [h["role"] for h in brain.calls[1][2]] == ["user", "assistant"]


def test_unknown_sender_blocked(env):
    conn, s = env
    m = Munim(conn, replace(s, owner_phones=["919999999999"]), brain=FakeBrain(), today=TODAY)
    assert "registered nahi" in m.handle("911111111111", "50 bag bhejo").to_owner


@pytest.mark.parametrize("text,expected", [
    ("haan", True), ("Haan, bhej do", True), ("हाँ", True), ("ok 👍", True), ("હા", True), ("✅ Approve", True),
    ("approve", True), ("nahi", False), ("cancel karo", False), ("नहीं", False), ("cancel", False),
    ("haan aur 10 bag saria bhi add karo usme", None), ("Verma ko 5 pipe", None), ("2", None),
])
def test_confirmation_words(text, expected):
    assert _confirmation(text) is expected


def test_money_formatting():
    assert inr(22420) == "₹22,420"
    assert inr(1234567.5) == "₹12,34,567.50"
    assert amount_in_words(34220) == "Rupees Thirty Four Thousand Two Hundred Twenty Only"
    assert amount_in_words(12345678.5) == "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight and Fifty Paise Only"
