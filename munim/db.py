import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    city TEXT,
    phone TEXT,                 -- E.164 without '+', for WhatsApp
    gstin TEXT,                 -- NULL = unregistered (URP)
    address TEXT,
    pincode TEXT,
    state_code TEXT,            -- 2-digit GST state code
    credit_limit REAL,          -- NULL = no limit
    language TEXT NOT NULL DEFAULT 'hinglish',  -- hinglish | hindi | gujarati | tamil | english
    kind TEXT NOT NULL DEFAULT 'customer'       -- customer | supplier
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    aliases TEXT DEFAULT '',    -- comma separated spoken names: "cement,सीमेंट,ultratech"
    unit TEXT NOT NULL,         -- bag, kg, pcs, ton, box
    rate REAL NOT NULL,         -- default selling price per unit, before GST
    purchase_rate REAL,         -- agreed buying price per unit (for margin + supplier rate check)
    gst_rate REAL NOT NULL,     -- percent
    hsn TEXT NOT NULL,
    stock REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    party_id INTEGER NOT NULL REFERENCES parties(id),
    date TEXT NOT NULL,
    due_date TEXT,
    taxable REAL NOT NULL,
    cgst REAL NOT NULL,
    sgst REAL NOT NULL,
    igst REAL NOT NULL,
    total REAL NOT NULL,
    pdf_path TEXT,
    eway_bill_path TEXT
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    quantity REAL NOT NULL,
    rate REAL NOT NULL,
    cost_rate REAL,             -- purchase rate at time of sale, for margin
    gst_rate REAL NOT NULL,
    taxable REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY,
    party_id INTEGER NOT NULL REFERENCES parties(id),
    bill_number TEXT,
    date TEXT NOT NULL,
    taxable REAL NOT NULL,
    tax REAL NOT NULL,
    total REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_lines (
    id INTEGER PRIMARY KEY,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    quantity REAL NOT NULL,
    rate REAL NOT NULL,
    batch TEXT
);

-- Party ledger. Balance = debit - credit: positive = party owes us, negative = we owe them.
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY,
    party_id INTEGER NOT NULL REFERENCES parties(id),
    date TEXT NOT NULL,
    debit REAL NOT NULL DEFAULT 0,
    credit REAL NOT NULL DEFAULT 0,
    narration TEXT NOT NULL,
    invoice_id INTEGER REFERENCES invoices(id)
);

CREATE TABLE IF NOT EXISTS stock_moves (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id),
    date TEXT NOT NULL,
    quantity REAL NOT NULL,          -- +in / -out
    reference TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,
    category TEXT NOT NULL,
    amount REAL NOT NULL,
    mode TEXT NOT NULL,
    note TEXT
);

-- Vouchers waiting to be pushed into TallyPrime by the desktop sync agent (tally.py)
CREATE TABLE IF NOT EXISTS tally_queue (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                -- sale | receipt | purchase | expense
    ref_id INTEGER NOT NULL,           -- invoices.id / ledger.id / purchases.id / expenses.id
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | synced | failed
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    synced_at TEXT
);

-- Party ledgers already created in Tally
CREATE TABLE IF NOT EXISTS tally_ledgers (
    party_id INTEGER PRIMARY KEY REFERENCES parties(id)
);

-- A write plan waiting for the owner to approve
CREATE TABLE IF NOT EXISTS pending (
    sender TEXT PRIMARY KEY,
    plan_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Short rolling chat history per sender, so "50 bag" can answer "kitne bag?"
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    sender TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- WhatsApp retries webhooks; remember what we already handled
CREATE TABLE IF NOT EXISTS processed_messages (
    id TEXT PRIMARY KEY
);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def party_balance(conn: sqlite3.Connection, party_id: int) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(debit),0) - COALESCE(SUM(credit),0) AS bal FROM ledger WHERE party_id=?",
        (party_id,),
    ).fetchone()
    return round(row["bal"], 2)


def open_debits(conn: sqlite3.Connection, party_id: int) -> list[dict]:
    """Unpaid bills, oldest first. Payments settle the oldest debit first (FIFO), as shops do."""
    rows = conn.execute(
        "SELECT l.date, l.debit, l.credit, l.narration, i.number, i.pdf_path FROM ledger l"
        " LEFT JOIN invoices i ON i.id = l.invoice_id WHERE l.party_id=? ORDER BY l.date, l.id",
        (party_id,),
    ).fetchall()
    paid = sum(r["credit"] for r in rows)
    open_items = []
    for r in rows:
        if not r["debit"]:
            continue
        settled = min(paid, r["debit"])
        paid -= settled
        if r["debit"] - settled > 0.005:
            open_items.append({
                "date": r["date"], "amount": round(r["debit"] - settled, 2),
                "ref": r["number"] or r["narration"], "pdf_path": r["pdf_path"],
            })
    return open_items
