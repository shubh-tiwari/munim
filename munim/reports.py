"""Voice P&L: sales, margin, collections and dead stock, computed in SQL (never by the LLM)."""

from __future__ import annotations

import io
import sqlite3
from datetime import date, timedelta

from .money import inr

EXPENSE_LABELS = {
    "rent": "Kiraya", "salary": "Salary", "transport": "Transport / bhada", "fuel": "Diesel / petrol",
    "electricity": "Bijli", "phone_internet": "Phone / internet", "loading_labour": "Loading / palledari",
    "repairs": "Repair", "office": "Office", "tea_snacks": "Chai-nashta", "bank_charges": "Bank charges",
    "other": "Other",
}

SPOKEN_PERIOD = {
    "today": "आज", "this_week": "इस हफ़्ते", "this_month": "इस महीने", "last_month": "पिछले महीने",
    "last_30_days": "पिछले तीस दिनों में", "this_year": "इस साल",
}

LABELS = {
    "today": "Aaj", "this_week": "Is hafte", "this_month": "Is mahine", "last_month": "Pichhle mahine",
    "last_30_days": "Pichhle 30 din", "this_year": "Is saal (FY)",
}


def period_range(period: str, today: date) -> tuple[date, date]:
    if period == "today":
        return today, today
    if period == "this_week":
        return today - timedelta(days=today.weekday()), today
    if period == "last_month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if period == "last_30_days":
        return today - timedelta(days=29), today
    if period == "this_year":  # Indian financial year, April-March
        start_year = today.year if today.month >= 4 else today.year - 1
        return date(start_year, 4, 1), today
    return today.replace(day=1), today


def summary(conn: sqlite3.Connection, period: str, today: date, dead_days: int = 60) -> tuple[str, bytes | None, str]:
    """Returns (WhatsApp text, chart PNG or None, Hindi text for a spoken voice-note reply)."""
    start, end = period_range(period, today)
    span = (start.isoformat(), end.isoformat())

    by_item = conn.execute(
        """SELECT it.name, SUM(il.taxable) AS sales, SUM(il.quantity * il.cost_rate) AS cost,
                  SUM(CASE WHEN il.cost_rate IS NULL THEN 1 ELSE 0 END) AS uncosted
           FROM invoice_lines il JOIN invoices i ON i.id = il.invoice_id JOIN items it ON it.id = il.item_id
           WHERE i.date BETWEEN ? AND ? GROUP BY it.id ORDER BY sales DESC""", span,
    ).fetchall()
    bills = conn.execute("SELECT COUNT(*) FROM invoices WHERE date BETWEEN ? AND ?", span).fetchone()[0]
    sales = sum(r["sales"] for r in by_item)
    cost = sum(r["cost"] or 0 for r in by_item)
    uncosted = sum(r["uncosted"] for r in by_item)
    margin = sales - cost
    collected = conn.execute(
        "SELECT COALESCE(SUM(l.credit),0) FROM ledger l JOIN parties p ON p.id=l.party_id"
        " WHERE p.kind='customer' AND l.date BETWEEN ? AND ?", span,
    ).fetchone()[0]
    purchased = conn.execute("SELECT COALESCE(SUM(total),0) FROM purchases WHERE date BETWEEN ? AND ?", span).fetchone()[0]
    receivable = conn.execute(
        "SELECT COALESCE(SUM(bal),0) FROM (SELECT SUM(debit)-SUM(credit) AS bal FROM ledger l"
        " JOIN parties p ON p.id=l.party_id WHERE p.kind='customer' GROUP BY l.party_id HAVING bal > 0)"
    ).fetchone()[0]

    expenses = conn.execute(
        "SELECT category, SUM(amount) AS amt FROM expenses WHERE date BETWEEN ? AND ? GROUP BY category"
        " ORDER BY amt DESC", span,
    ).fetchall()
    spent = sum(e["amt"] for e in expenses)
    net = margin - spent

    cutoff = (today - timedelta(days=dead_days)).isoformat()
    dead = conn.execute(
        """SELECT it.name, it.stock, it.unit, it.stock * COALESCE(it.purchase_rate, it.rate) AS value,
                  (SELECT MAX(date) FROM stock_moves m WHERE m.item_id = it.id AND m.quantity < 0) AS last_sale
           FROM items it WHERE it.stock > 0 AND NOT EXISTS (
               SELECT 1 FROM stock_moves m WHERE m.item_id = it.id AND m.quantity < 0 AND m.date >= ?)
           ORDER BY value DESC""", (cutoff,),
    ).fetchall()

    label = LABELS.get(period, period)
    lines = [
        f"📊 *{label}* ({start:%d %b} – {end:%d %b})",
        f"Bikri: *{inr(sales)}* ({bills} bill, GST ke bina)",
        f"Gross margin: *{inr(margin)}*" + (f" ({margin / sales * 100:.1f}%)" if sales else ""),
        f"Collection: {inr(collected)}",
        f"Purchase: {inr(purchased)}",
        f"Market mein kul baki: {inr(receivable)}",
    ]
    if expenses:
        lines.append(f"Kharche: {inr(spent)} (" + ", ".join(
            f"{EXPENSE_LABELS.get(e['category'], e['category'])} {inr(e['amt'])}" for e in expenses) + ")")
    else:
        lines.append("Kharche: koi entry nahi (\"500 ka diesel\" jaisa bolke daalo)")
    lines.append(f"{'📈' if net >= 0 else '📉'} *Net munafa: {inr(net)}*" + (f" ({net / sales * 100:.1f}%)" if sales else ""))
    if uncosted:
        lines.append(f"ℹ️ {uncosted} line mein purchase rate nahi tha — margin thoda zyada dikh raha hai.")
    if dead:
        lines.append(f"\n🧊 *Dead stock* ({dead_days}+ din se nahi bika):")
        lines += [f"• {d['name']}: {d['stock']:g} {d['unit']} ({inr(d['value'])})"
                  + (f", last sale {date.fromisoformat(d['last_sale']):%d %b}" if d["last_sale"] else ", kabhi nahi bika")
                  for d in dead]
        lines.append(f"Kul phansa paisa: *{inr(sum(d['value'] for d in dead))}*")
    else:
        lines.append(f"\n✅ Koi dead stock nahi ({dead_days} din).")

    return "\n".join(lines), _chart(by_item, label) if by_item else None, _spoken(
        period, sales, bills, margin, spent, net, receivable, dead)


def _rupees(x) -> str:
    """Digits for the TTS engine to read: 186000 -> '1,86,000 रुपये'."""
    return inr(round(x)).lstrip("-").removeprefix("₹") + " रुपये"


def _spoken(period, sales, bills, margin, spent, net, receivable, dead) -> str:
    when = SPOKEN_PERIOD.get(period, "इस महीने")
    parts = [f"{when} की बिक्री {_rupees(sales)} रही, {bills} बिल में।"]
    if sales:
        parts.append(f"ग्रॉस मार्जिन {_rupees(margin)}, यानी {margin / sales * 100:.1f} प्रतिशत।")
    if spent:
        parts.append(f"खर्चे {_rupees(spent)} हुए, तो नेट {'मुनाफ़ा' if net >= 0 else 'घाटा'} {_rupees(net)} है।")
    parts.append(f"बाज़ार में कुल {_rupees(receivable)} बाकी हैं।")
    if dead:
        top = dead[0]
        parts.append(f"डेड स्टॉक में {_rupees(sum(d['value'] for d in dead))} फँसे हैं, "
                     f"सबसे ज़्यादा {top['name']} में।")
    else:
        parts.append("कोई डेड स्टॉक नहीं है।")
    return " ".join(parts)


def _chart(by_item, label: str) -> bytes:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [r["name"] for r in by_item][:8][::-1]
    sales = [r["sales"] / 1000 for r in by_item][:8][::-1]
    margin = [(r["sales"] - (r["cost"] or 0)) / 1000 for r in by_item][:8][::-1]

    fig, ax = plt.subplots(figsize=(7, 0.6 * len(names) + 1.6), dpi=150)
    y = range(len(names))
    ax.barh([i + 0.2 for i in y], sales, height=0.38, color="#2f6fdf", label="Sales")
    ax.barh([i - 0.2 for i in y], margin, height=0.38, color="#1aa37a", label="Gross margin")
    ax.set_yticks(list(y), names)
    ax.set_xlabel("₹ thousand")
    ax.set_title(f"{label}: sales vs margin by item", loc="left", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="lower right")
    for i, v in enumerate(sales):
        ax.text(v, i + 0.2, f" {v:,.1f}k", va="center", fontsize=8)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()
