"""Demo business: a building-materials distributor in Lucknow (UP, GST state 09).

History is created by replaying plans through the real Engine on past dates,
so ledgers, stock and invoices are internally consistent.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from .config import Settings
from .schemas import Action, LineItem, Plan

PARTIES = [
    # name, city, phone, gstin, address, pincode, state, credit_limit, language, kind
    ("Shri Balaji Sharma Trading Co.", "Lucknow", "919800000001", "09AAKFS1234L1Z2", "Aminabad, Lucknow",
     "226018", "09", 100000, "hinglish", "customer"),
    ("R.K. Sharma Hardware", "Barabanki", "919800000002", "09AABPS5678M1Z9", "Station Road, Barabanki",
     "225001", "09", 50000, "hindi", "customer"),
    ("Verma Hardware", "Lucknow", "919800000003", "09AABPV5678M1Z1", "Chinhat, Lucknow", "226028", "09",
     75000, "hinglish", "customer"),
    ("Patel Construction", "Ahmedabad", "919800000004", "24AAGCP9012N1Z4", "Naroda, Ahmedabad", "382330", "24",
     300000, "gujarati", "customer"),
    ("Murugan Builders", "Chennai", "919800000005", "33AAHFM3456P1Z7", "Ambattur, Chennai", "600053", "33",
     200000, "tamil", "customer"),
    ("Raju Kirana", "Lucknow", None, None, "Gomti Nagar, Lucknow", "226010", "09", 10000, "hinglish", "customer"),
    ("Awadh Cement Agency", "Lucknow", "919800000009", "09AAFCA7777Q1Z3", "Talkatora, Lucknow", "226011", "09",
     None, "hinglish", "supplier"),
]

ITEMS = [
    # name, aliases, unit, sell rate, purchase rate, gst%, hsn, opening stock
    ("Cement", "cement,सीमेंट,ultratech,ambuja,siment", "bag", 380, 330, 18, "2523", 600),
    ("TMT Saria 12mm", "saria,sariya,सरिया,tmt,rod,12mm", "kg", 62, 55, 18, "7214", 8000),
    ("Bricks", "eent,ईंट,int,brick", "pcs", 8, 6.2, 12, "6901", 20000),
    ("Sand", "reta,ret,रेत,balu,baalu", "ton", 1500, 1150, 5, "2505", 40),
    ("Asian Paints White Primer", "primer,asian primer,white primer,प्राइमर", "box", 1450, 1220, 18, "3209", 60),
    ("PVC Pipe 4 inch", "pipe,pvc,पाइप", "pcs", 450, 360, 18, "3917", 120),
    ("Wall Putty 40kg", "putty,पुट्टी,birla putty", "bag", 780, 640, 18, "3214", 35),
]


def _act(type, party=None, items=(), **kw) -> Action:
    base = dict(credit_days=None, amount=None, payment_mode=None, generate_eway_bill=False, send_payment_link=False,
                vehicle_number=None, overdue_days=None, bill_number=None, bill_total=None, period=None,
                expense_category=None, note=None)
    base.update(kw)
    return Action(type=type, party=party, items=[LineItem(item=i, quantity=q, rate=None, batch=None) for i, q in items],
                  **base)


def _plan(*actions: Action) -> Plan:
    return Plan(language="Hinglish", actions=list(actions), needs_clarification=False,
                clarification_question=None, confirmation_text="")


# (days ago, actions)
HISTORY = [
    (75, [_act("create_sale", "Shri Balaji Sharma Trading Co.", [("Cement", 60)], credit_days=30)]),
    (62, [_act("create_sale", "R.K. Sharma Hardware", [("TMT Saria 12mm", 400)], credit_days=30)]),
    (58, [_act("create_sale", "Raju Kirana", [("Bricks", 800)], credit_days=15)]),
    (55, [_act("create_sale", "Murugan Builders", [("Asian Paints White Primer", 12)], credit_days=45)]),
    (40, [_act("record_payment", "Shri Balaji Sharma Trading Co.", amount=15000, payment_mode="upi")]),
    (33, [_act("create_sale", "Verma Hardware", [("Cement", 50), ("Sand", 4)], credit_days=30)]),
    (26, [_act("create_sale", "Shri Balaji Sharma Trading Co.", [("TMT Saria 12mm", 300)], credit_days=15)]),
    (20, [_act("record_purchase", "Awadh Cement Agency", [("Cement", 200)], bill_number="ACA/1187")]),
    (12, [_act("create_sale", "Patel Construction", [("Cement", 120), ("TMT Saria 12mm", 900)], credit_days=30)]),
    (9, [_act("record_payment", "Verma Hardware", amount=10000, payment_mode="cash")]),
    (6, [_act("create_sale", "Verma Hardware", [("Bricks", 3000), ("Asian Paints White Primer", 8)], credit_days=30)]),
    (3, [_act("create_sale", "Murugan Builders", [("Cement", 80)], credit_days=30)]),
    (1, [_act("record_payment", "Patel Construction", amount=50000, payment_mode="bank")]),
    # Expenses this month (for net profit)
    (28, [_act("record_expense", amount=8000, expense_category="rent", payment_mode="bank", note="Godown rent")]),
    (28, [_act("record_expense", amount=9000, expense_category="salary", payment_mode="upi", note="Ramu")]),
    (10, [_act("record_expense", amount=2500, expense_category="fuel", payment_mode="cash", note="Tempo diesel")]),
]


def seed(conn: sqlite3.Connection, settings: Settings, today: date | None = None, make_pdfs: bool = False) -> None:
    from .engine import Engine

    if conn.execute("SELECT COUNT(*) FROM parties").fetchone()[0]:
        return
    today = today or date.today()
    conn.executemany(
        "INSERT INTO parties(name, city, phone, gstin, address, pincode, state_code, credit_limit, language, kind)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)", PARTIES,
    )
    conn.executemany(
        "INSERT INTO items(name, aliases, unit, rate, purchase_rate, gst_rate, hsn, stock) VALUES (?,?,?,?,?,?,?,?)",
        ITEMS,
    )
    for days_ago, actions in HISTORY:
        res = Engine(conn, settings, today - timedelta(days=days_ago), make_pdfs=make_pdfs).run(_plan(*actions), False)
        assert res.ok, res.errors
