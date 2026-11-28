"""Live checks of Claude's extraction on real-world phrasing. Costs a few cents per run.

    ANTHROPIC_API_KEY=... pytest tests/test_brain_live.py -v
"""

import os
from dataclasses import replace
from datetime import date

import pytest

from munim.brain import Brain, build_context
from munim.config import Settings
from munim.db import connect
from munim.seed import seed

pytestmark = pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="needs ANTHROPIC_API_KEY")
TODAY = date(2026, 11, 29)


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    s = replace(Settings(), data_dir=tmp_path_factory.mktemp("d"))
    conn = connect(":memory:")
    seed(conn, s, today=TODAY)
    return Brain(s), build_context(conn, TODAY)


CASES = [
    # (message, expected action types, checks on the first action)
    ("Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar.",
     ["create_sale"], dict(party="Verma Hardware", credit_days=30, item="Asian Paints White Primer", qty=20, rate=1450)),
    ("sharma trading ko pachas bag cement bhej do pandrah din ka credit aur pichla balance remind kara do",
     ["create_sale", "send_reminder"], dict(party="Shri Balaji Sharma Trading Co.", qty=50, credit_days=15)),
    ("Jin logon ka 45 din se upar payment pending hai, unko aaj reminder bhej do",
     ["send_reminder"], dict(party=None, overdue_days=45)),
    ("Is mahine ka net margin kitna raha aur kaunsa item dead stock pada hai?", ["business_summary"], {}),
    ("Patel Construction થી ૫૦૦૦૦ રૂપિયા બેંક માં આવ્યા", ["record_payment"],
     dict(party="Patel Construction", amount=50000)),
    ("முருகன் பில்டர்ஸ்க்கு 30 பை சிமெண்ட் அனுப்பு", ["create_sale"], dict(party="Murugan Builders", qty=30)),
    ("सरिया कितना बचा है?", ["check_stock"], {}),
]


@pytest.mark.parametrize("message,types,checks", CASES)
def test_extraction(ctx, message, types, checks):
    brain, context = ctx
    plan = brain.plan(message, context, [])
    assert not plan.needs_clarification, plan.clarification_question
    assert [a.type for a in plan.actions] == types
    a = plan.actions[0]
    if "party" in checks:
        assert a.party == checks["party"]
    for key in ("credit_days", "overdue_days", "amount"):
        if key in checks:
            assert getattr(a, key) == checks[key]
    if "item" in checks:
        assert a.items[0].item == checks["item"]
    if "qty" in checks:
        assert a.items[0].quantity == checks["qty"]
    if "rate" in checks:
        assert a.items[0].rate == checks["rate"]


def test_ambiguous_sharma_is_not_guessed(ctx):
    brain, context = ctx
    plan = brain.plan("Sharma ko 10 bag cement bhej do", context, [])
    if not plan.needs_clarification:  # either Claude asks, or it leaves the name for the engine to ask
        assert plan.actions[0].party not in ("Shri Balaji Sharma Trading Co.", "R.K. Sharma Hardware")
