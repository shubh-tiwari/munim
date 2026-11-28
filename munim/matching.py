"""Fuzzy matching for Indian business and SKU names.

"sharma trader", "Shri Balaji Sharma Trading Co." and "M/s Sharma Traders Pvt Ltd"
should all meet in the middle. Honorifics and company suffixes are dropped and
words are compared by stem (first 4 letters), so traders ~ trading.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from rapidfuzz import fuzz

NOISE = {
    "shri", "sri", "shree", "ms", "m/s", "messrs", "co", "company", "pvt", "private", "ltd", "limited",
    "and", "ji", "the", "llp", "enterprise", "enterprises", "firm", "&", "wale", "wala", "waale",
}

AMBIGUITY_MARGIN = 5      # scores this close to the best are treated as a tie
MIN_SCORE = 80


def _stems(name: str) -> str:
    words = re.sub(r"[^\w\s]", " ", name.lower()).split()
    merged: list[str] = []  # initials: "R. K." / "r k" / "rk" all become "rk"
    for w in words:
        if len(w) == 1 and merged and len(merged[-1]) < 4 and merged[-1].isalpha() and merged[-1] not in NOISE:
            merged[-1] += w
        else:
            merged.append(w)
    return " ".join(w[:4] for w in merged if w not in NOISE and len(w) > 1)


@dataclass
class Match:
    best: object | None          # the single winner, if unambiguous
    candidates: list             # tied candidates when ambiguous


def match(query: str, rows: Sequence, names_of=lambda r: [r["name"]]) -> Match:
    q = query.strip().lower()
    if not q:
        return Match(None, [])
    for r in rows:  # exact name / alias wins outright
        if any(q == n.strip().lower() for n in names_of(r)):
            return Match(r, [])

    q_stems = _stems(q) or q
    scored = []
    for r in rows:
        score = max(
            max(fuzz.token_set_ratio(q_stems, _stems(n) or n.lower()) for n in names_of(r)),
            max(fuzz.WRatio(q, n.lower()) for n in names_of(r)) - 5,
        )
        scored.append((score, r))
    scored.sort(key=lambda t: t[0], reverse=True)
    if not scored or scored[0][0] < MIN_SCORE:
        return Match(None, [])
    top = scored[0][0]
    tied = [r for s, r in scored if s >= top - AMBIGUITY_MARGIN and s >= MIN_SCORE]
    return Match(tied[0], []) if len(tied) == 1 else Match(None, tied)
