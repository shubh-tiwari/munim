"""All money math in Decimal with GST-style half-up rounding to paise."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

PAISE = Decimal("0.01")


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def r2(x) -> Decimal:
    return D(x).quantize(PAISE, rounding=ROUND_HALF_UP)


def inr(amount) -> str:
    """Indian digit grouping: 123456.5 -> ₹1,23,456.50"""
    amount = r2(amount)
    neg = amount < 0
    whole, frac = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    s = f"₹{whole}" if frac == "00" else f"₹{whole}.{frac}"
    return f"-{s}" if neg else s


_ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen "
         "Sixteen Seventeen Eighteen Nineteen").split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below_100(n: int) -> str:
    return _ONES[n] if n < 20 else _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])


def _below_1000(n: int) -> str:
    h, rest = divmod(n, 100)
    parts = [f"{_ONES[h]} Hundred"] if h else []
    if rest:
        parts.append(_below_100(rest))
    return " ".join(parts)


def amount_in_words(amount) -> str:
    """Indian system, as printed on GST invoices: 'Rupees Twenty Two Thousand Four Hundred Twenty Only'."""
    amount = r2(amount)
    rupees, paise = int(amount), int((amount - int(amount)) * 100)
    if rupees == 0:
        words = "Zero"
    else:
        parts, n = [], rupees
        crore, n = divmod(n, 10_000_000)
        lakh, n = divmod(n, 100_000)
        thousand, n = divmod(n, 1000)
        if crore:
            parts.append(f"{_below_1000(crore) if crore < 1000 else amount_in_words(crore)} Crore")
        if lakh:
            parts.append(f"{_below_100(lakh)} Lakh")
        if thousand:
            parts.append(f"{_below_100(thousand)} Thousand")
        if n:
            parts.append(_below_1000(n))
        words = " ".join(parts)
    tail = f" and {_below_100(paise)} Paise" if paise else ""
    return f"Rupees {words}{tail} Only"
