"""Expenses / net profit, Tally sync, WhatsApp templates, voice in and out. No network: fakes only."""

import base64
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import date

import httpx
import pytest

from munim import stt, tally, templates, tts
from munim.config import Settings
from munim.db import connect
from munim.engine import Engine
from munim.seed import _act as act
from munim.seed import _plan, seed
from tests.test_munim import FakeBrain, plan

TODAY = date(2026, 11, 29)


@pytest.fixture
def env(tmp_path):
    s = replace(Settings(), data_dir=tmp_path, owner_phones=[], auto_approve_below=0)
    conn = connect(":memory:")
    seed(conn, s, today=TODAY)
    return conn, s


# ---------- expenses & net profit ----------

def test_expense_entry_and_net_profit_with_spoken_summary(env):
    conn, s = env
    from munim.agent import Munim

    m = Munim(conn, s, brain=FakeBrain(
        plan(act("record_expense", amount=800, expense_category="fuel", payment_mode="cash", note="tempo diesel")),
        plan(act("business_summary", period="this_month")),
    ), today=TODAY, make_pdfs=False)
    draft = m.handle("owner", "aaj 800 ka diesel dalwaya")
    assert draft.needs_approval and "₹800" in draft.to_owner and "Diesel" in draft.to_owner
    m.handle("owner", "haan")

    out = m.handle("owner", "is mahine ka munafa?")
    # gross 25,640 - expenses (8,000 rent + 9,000 salary + 2,500 + 800 diesel = 20,300) = 5,340
    assert "Kharche: ₹20,300" in out.to_owner and "Net munafa: ₹5,340" in out.to_owner
    assert "नेट मुनाफ़ा 5,340 रुपये" in out.voice_text
    assert out.voice_text.startswith("इस महीने की बिक्री 1,86,000 रुपये")
    assert "PVC Pipe 4 inch" in out.voice_text


# ---------- Tally ----------

def _ledger_amounts(voucher_xml: str) -> list[tuple[str, str, float]]:
    root = ET.fromstring(voucher_xml)
    return [(e.findtext("LEDGERNAME"), e.findtext("ISDEEMEDPOSITIVE"), float(e.findtext("AMOUNT")))
            for e in root.iter("ALLLEDGERENTRIES.LIST")]


def test_every_committed_entry_is_queued_and_builds_balanced_vouchers(env):
    conn, s = env
    kinds = [r[0] for r in conn.execute("SELECT kind FROM tally_queue ORDER BY id")]
    assert kinds.count("sale") == 9 and kinds.count("receipt") == 3
    assert kinds.count("purchase") == 1 and kinds.count("expense") == 3
    for job in tally.pending_jobs(conn, s):
        entries = _ledger_amounts(job["voucher"])
        assert abs(sum(a for _, _, a in entries)) < 0.005, job        # debits == credits
        for _, deemed_positive, amount in entries:                      # Tally sign convention
            assert (deemed_positive == "Yes") == (amount < 0)
        ET.fromstring(tally.envelope("Vouchers", job["voucher"], "Gupta"))   # well-formed envelope


def test_sale_voucher_contents(env):
    conn, s = env
    inv_id = conn.execute("SELECT id FROM invoices WHERE number='INV/2026-27/0007'").fetchone()[0]  # Patel, IGST
    xml, party = tally.build(conn, s, "sale", inv_id)
    entries = dict((n, a) for n, _, a in _ledger_amounts(xml))
    assert entries == {"Patel Construction": -119652.0, "Sales GST": 101400.0, "Output IGST": 18252.0}
    assert "<BILLTYPE>New Ref</BILLTYPE>" in xml and "<DATE>20261117</DATE>" in xml
    master = tally.party_master(party)
    assert "<PARENT>Sundry Debtors</PARENT>" in master and "<LEDSTATENAME>Gujarat</LEDSTATENAME>" in master


def test_cancelled_draft_never_reaches_tally(env):
    conn, s = env
    before = conn.execute("SELECT COUNT(*) FROM tally_queue").fetchone()[0]
    Engine(conn, s, TODAY, make_pdfs=False).run(plan(act("record_expense", amount=500, expense_category="other")), True)
    assert conn.execute("SELECT COUNT(*) FROM tally_queue").fetchone()[0] == before


def test_sync_against_fake_tally(env):
    conn, s = env
    seen = []

    def tally_server(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        seen.append(body)
        if "EXP-" in body and "Fuel Expenses" in body:     # pretend this ledger is missing in Tally
            return httpx.Response(200, text="<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS>"
                                            "<LINEERROR>Ledger 'Fuel Expenses' does not exist!</LINEERROR></RESPONSE>")
        return httpx.Response(200, text="<RESPONSE><CREATED>1</CREATED><ALTERED>0</ALTERED><ERRORS>0</ERRORS></RESPONSE>")

    client = httpx.Client(transport=httpx.MockTransport(tally_server))
    jobs = tally.pending_jobs(conn, s)
    done, failed = tally.run_jobs(jobs, "http://tally", "Gupta", lambda *a: tally.ack(conn, *a), client)
    assert (done, failed) == (15, 1)
    err = conn.execute("SELECT error FROM tally_queue WHERE status='failed'").fetchone()[0]
    assert "Fuel Expenses" in err
    # each party's ledger master is sent once, then remembered
    masters = [b for b in seen if "<REPORTNAME>All Masters</REPORTNAME>" in b]
    assert len(masters) == conn.execute("SELECT COUNT(*) FROM tally_ledgers").fetchone()[0] == 7
    assert len(tally.pending_jobs(conn, s)) == 1          # only the failed one is retried


def test_parse_tally_response():
    r = tally.parse_response("<RESPONSE><CREATED>2</CREATED><ALTERED>1</ALTERED><ERRORS>0</ERRORS></RESPONSE>")
    assert r.ok and r.created == 2
    assert not tally.parse_response("<RESPONSE><LINEERROR>Voucher totals do not match!</LINEERROR></RESPONSE>").ok


# ---------- WhatsApp templates ----------

def test_template_definitions_follow_whatsapp_rules():
    defs = templates.definitions()
    assert len(defs) == 10 and {d["language"] for d in defs} == {"en", "en_US", "hi", "gu", "ta"}
    for d in defs:
        body = next(c for c in d["components"] if c["type"] == "BODY")
        text = body["text"]
        n_vars = len(set(re.findall(r"\{\{(\d+)\}\}", text)))
        assert len(text) <= 1024
        assert not re.match(r"^\s*\{\{", text) and not re.search(r"\}\}\s*$", text), "no variable at start/end"
        assert not re.search(r"\}\}\s*\{\{", text), "no adjacent variables"
        assert len(body["example"]["body_text"][0]) == n_vars
        assert d["category"] == "UTILITY" and re.fullmatch(r"[a-z0-9_]+", d["name"])


def test_reminder_goes_as_template_with_statement_pdf(env):
    conn, s = env
    res = Engine(conn, s, TODAY, make_pdfs=True).run(plan(act("send_reminder", "R.K. Sharma Hardware")), False)
    [out] = res.outbox
    t = out.template
    assert (t.name, t.lang_code) == ("munim_payment_reminder", "hi")
    assert all("\n" not in p and "\t" not in p for p in t.params)
    assert t.params[2] == "₹29,264" and out.text.startswith("नमस्ते R.K. Sharma Hardware जी")
    assert t.header_document.read_bytes()[:4] == b"%PDF"


def test_whatsapp_template_payload(env, monkeypatch):
    conn, s = env
    import munim.whatsapp as wa

    sent = []
    monkeypatch.setattr(wa, "upload", lambda path, mime=None: "MEDIA123")
    monkeypatch.setattr(wa, "_post", sent.append)
    res = Engine(conn, s, TODAY, make_pdfs=True).run(plan(act("send_reminder", "Murugan Builders")), False)
    wa.send_template(res.outbox[0])
    [payload] = sent
    assert payload["type"] == "template" and payload["template"]["language"] == {"code": "ta"}
    header, body = payload["template"]["components"]
    assert header["parameters"][0] == {"type": "document", "document": {"id": "MEDIA123"}}
    assert [p["text"] for p in body["parameters"]][2] == "₹56,404"   # all pending: 20,532 + 35,872


# ---------- voice ----------

def _tone(path, seconds):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}",
                    str(path)], check=True)


def _probe(path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)["streams"][0]


def test_tts_reply_becomes_whatsapp_voice_note(tmp_path, monkeypatch):
    wav = tmp_path / "s.wav"
    _tone(wav, 2)
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(json)
        return httpx.Response(200, json={"request_id": "r", "audios": [base64.b64encode(wav.read_bytes()).decode()]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(tts.httpx, "post", fake_post)
    note = tts.speak("इस महीने की बिक्री 1,86,000 रुपये रही।", tmp_path / "reply.ogg")
    stream = _probe(note)
    assert stream["codec_name"] == "opus" and stream["channels"] == 1      # WhatsApp voice-note format
    assert calls[0]["language_code"] == "hi-IN" and calls[0]["model"] == "bulbul:v3"


def test_long_voice_note_is_chunked_for_sarvam(tmp_path, monkeypatch):
    long_note = tmp_path / "long.ogg"
    _tone(long_note, 60)
    sent = []

    def fake_post(url, headers, files, data, timeout):
        sent.append((files["file"][0], data))
        return httpx.Response(200, json={"transcript": f"part{len(sent)}"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(stt.httpx, "post", fake_post)
    text = stt._sarvam(long_note, ["Verma Hardware", "Cement"])
    assert text == "part1 part2 part3"
    assert sent[0][1]["model"] == "saaras:v4" and json.loads(sent[0][1]["keyterms"]) == ["Verma Hardware", "Cement"]
