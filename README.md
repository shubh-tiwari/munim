# Munim 🧾🎙️

**A WhatsApp bookkeeper for India's small distributors and wholesalers.**
Send a voice note in Hinglish, Hindi, Gujarati or Tamil, or a photo of a supplier bill. Munim drafts
the GST invoice, ledger entry, stock movement or payment reminder. You tap **✅ Approve**, and only then
is anything saved, sent to customers, or synced to Tally.

> *"Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar."*
>
> → GST invoice PDF with a UPI QR code, ledger updated, stock reduced, credit limit checked, Tally voucher queued.

---

## Contents

- [Why](#why)
- [See it work](#see-it-work)
- [What it does](#what-it-does)
- [How it stays safe with money](#how-it-stays-safe-with-money)
- [Architecture](#architecture)
- [Quickstart (5 minutes)](#quickstart-5-minutes)
- [Going live](#going-live): WhatsApp · message templates · voice · TallyPrime
- [GST notes](#gst-notes) (including e-way bills)
- [Configuration](#configuration)
- [Testing](#testing)
- [Cost](#cost)
- [Status: what's verified and what isn't](#status-whats-verified-and-what-isnt)
- [Design choices](#design-choices)
- [Project layout](#project-layout)
- [Roadmap](#roadmap)

---

## Why

Tier-2 and Tier-3 factory owners, distributors and shopkeepers run their business on the phone, not
in Tally or Zoho dashboards. Their bookkeeping lags by days, udhaar (credit) piles up because nobody
sends reminders, and supplier overcharges slip through.

Munim makes WhatsApp the whole interface. It covers the handful of things a distributor does every
day, done well, rather than 100 ERP features.

---

## See it work

These are real outputs from the engine with the bundled demo data, a building-materials distributor
in Lucknow.

**1. Voice note → draft invoice → approve**

```text
👤 🎤 "Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar"

🤖 📝 DRAFT — Verma Hardware ko 20 box Asian Paints White Primer, ₹1450 rate, 30 din udhaar.

   🧾 INV/2026-27/0010 — Verma Hardware
   • 20 box Asian Paints White Primer @ ₹1,450 = ₹29,000
   GST: CGST ₹2,610 + SGST ₹2,610
   Total: ₹34,220 | 30 din udhaar (due 29 Dec)

   ⚠️ Verma Hardware ki credit limit ₹75,000 hai — is bill ke baad baki ₹93,508 ho jayega.

   [ ✅ Approve ]  [ ❌ Cancel ]

👤 ✅ Approve
🤖 ✅ Ho gaya!  📎 INV-2026-27-0010.pdf
```

**2. Collecting udhaar from everyone at once**

```text
👤 🎤 "Jin logon ka 45 din se upar payment pending hai, unko aaj reminder bhej do"

🤖 📝 DRAFT — 📤 Reminder (45+ din purane) — 3 party ko, total ₹68,868:
   • Murugan Builders: ₹20,532 (1 bill, tamil)
   • R.K. Sharma Hardware: ₹29,264 (1 bill, hindi)
   • ⚠️ Raju Kirana: ₹7,168 — phone number nahi hai
   • Shri Balaji Sharma Trading Co.: ₹11,904 (1 bill, hinglish)
```

Each party then gets a message in **their own** language, with a PDF statement of their pending bills attached:

```text
வணக்கம் Murugan Builders 🙏
Gupta Building Materials சார்பாக நினைவூட்டல்: உங்கள் நிலுவைத் தொகை ₹20,532.
பில்கள்: INV/2026-27/0004 ₹20,532 (05 Oct)
பணம் செலுத்த: upi://pay?pa=guptabm%40okaxis&am=20532.00&...
நன்றி!
```

**3. When the name is ambiguous, Munim asks**

```text
👤 🎤 "Sharma ko 5 bag cement bhej do"
🤖 Kaunse 'Sharma'?
   1. R.K. Sharma Hardware (Barabanki)
   2. Shri Balaji Sharma Trading Co. (Lucknow)
   Number ya poora naam bolo.
```

**4. The month's numbers, as text, a chart and a voice note**

```text
👤 🎤 "Is mahine ka margin kitna raha aur kaunsa item dead stock pada hai?"

🤖 📊 Is mahine (01 Nov – 29 Nov)
   Bikri: ₹2,15,000 (5 bill, GST ke bina)
   Gross margin: ₹30,240 (14.1%)
   Collection: ₹60,000
   Purchase: ₹77,880
   Market mein kul baki: ₹2,89,848
   Kharche: ₹19,500 (Salary ₹9,000, Kiraya ₹8,000, Diesel / petrol ₹2,500)
   📈 Net munafa: ₹10,740 (5.0%)

   🧊 Dead stock (60+ din se nahi bika):
   • PVC Pipe 4 inch: 120 pcs (₹43,200), kabhi nahi bika
   • Wall Putty 40kg: 35 bag (₹22,400), kabhi nahi bika
   Kul phansa paisa: ₹65,600

   🔊 "इस महीने की बिक्री 2,15,000 रुपये रही, 5 बिल में। ग्रॉस मार्जिन 30,240 रुपये..."
```

| GST invoice (sent to the buyer) | Statement attached to reminders | P&L chart |
|---|---|---|
| ![Invoice](docs/invoice.png) | ![Statement](docs/statement.png) | ![Chart](docs/pnl-chart.png) |

---

## What it does

| You send | Munim does |
|---|---|
| 🎤 **Sale.** *"Gupta Hardware ko 20 box primer, rate 1450, 30 din udhaar"* | Finds the party and item even when the name is misheard → checks stock, credit limit and GSTIN → works out GST (CGST + SGST within the state, IGST across states) → **draft** → on approve: invoice PDF with UPI QR, ledger entry, stock out, e-way bill data if the bill is over ₹50,000 |
| 🎤 **Payment received.** *"Patel se 50,000 bank mein aaye"* | Records it against the party, shows the new balance, and flags advance payments |
| 🎤 **Udhaar reminders.** *"45 din se upar wale sabko reminder"* or *"Sharma ko yaad dila do"* | Works out overdue bills (payments are applied to the oldest bills first, as shops do) → one WhatsApp per party **in their language** with a statement PDF and UPI link |
| 📷 **Supplier bill photo** (printed, handwritten, crumpled) | Reads the items, batch numbers, rates and printed total → **flags rates above the agreed price** ("₹345 vs agreed ₹330, ₹1,500 extra") and **totals that don't add up** → on approve: stock in, supplier ledger. Rejects duplicate bill numbers |
| 🎤 **Expense.** *"Aaj 800 ka diesel dalwaya, cash"* | Records it under a category (rent, salary, fuel, bijli, labour…) so net profit is real |
| 🎤 **Questions.** *"Is mahine ka margin?"*, *"Sharma ka kitna baki?"*, *"Saria kitna bacha?"* | Answers straight from the books: net profit, dead stock, balances, stock. P&L also comes as a chart and a Hindi voice note |

Every approved entry is also queued for **TallyPrime**, so the accountant's books stay in sync.

---

## How it stays safe with money

Owners won't trust an AI that makes up numbers or makes entries on its own. Munim is built around that.

1. **The AI never does math.** Claude only turns speech or photos into a fixed set of fields: *party,
   item, quantity, rate, credit days*. Every rupee figure (GST, totals, balances, margins) is calculated
   in Python with exact decimal arithmetic (`engine.py`, `reports.py`). Even Claude's one-line summary
   is told never to state amounts.
2. **Nothing is saved until you approve.** Each request is first run as a rehearsal and then undone,
   which gives exact totals for the draft without writing anything. It is saved only when you tap
   Approve. If any part of a request fails (not enough stock, unknown item), none of it is saved.
3. **When unsure, it asks.** Two Sharmas? It asks which one. Missing quantity? It asks.
4. **It warns before it saves.** Credit limit crossed, buyer without a GSTIN, supplier overcharging,
   new party, bill total mismatch: all of these appear in the draft.
5. **Messages to customers are fixed templates**, not AI-written text. What customers receive is
   exactly what was reviewed.
6. **Only your numbers can give orders** (`OWNER_PHONES`). WhatsApp webhook signatures are verified.
7. **You can turn on auto-approve once you trust it.** Set `AUTO_APPROVE_BELOW=10000` and small,
   clean entries (no warnings) are saved without asking. It's off by default.
8. **Tally only sees approved entries.** Entries are queued for Tally at the moment they are saved, so
   drafts and cancelled requests can never reach your books.

---

## Architecture

```
                 ┌──────────────────────────── WhatsApp Cloud API ────────────────────────────┐
                 │  voice note · text · bill photo · Approve/Cancel button                    │
                 └───────────────┬─────────────────────────────────────────▲──────────────────┘
                                 ▼                                         │ text · buttons · PDFs
   whatsapp.py  webhook (signature check, dedupe, owner allow-list)       │ chart · voice note
        │                                                                  │ templates to parties
        ├─ stt.py ── Sarvam saaras:v4  │ faster-whisper + Silero VAD       │
        ▼                                                                  │
   agent.py ── state machine:  understand → DRAFT → approve / cancel → save ┘
        │
        ├─ brain.py ─── Claude (structured output) ── message/photo ─► Plan  (no DB, no math)
        │
        └─ engine.py ── GST · ledger · stock · credit limit · dues  (Decimal, one SQLite transaction)
              ├─ reports.py ─── P&L, dead stock, chart, spoken summary
              ├─ documents.py ─ invoice / statement PDF + UPI QR, e-way bill JSON
              ├─ templates.py ─ WhatsApp templates (Hinglish · Hindi · Gujarati · Tamil · English)
              └─ tally_queue ─► tally.py (desktop agent on the shop PC) ─► TallyPrime :9000
```

**What happens to one message:**
1. The webhook acks Meta right away and does the work in the background (Meta retries slow webhooks).
2. Voice is transcribed. Party and item names are passed to the speech engine as hints so they're spelled right.
3. Claude gets the transcript plus the list of parties and items, and returns a typed `Plan`.
4. Questions (balance, stock, P&L) are answered straight away. Anything that changes the books is
   rehearsed and shown as a **draft**.
5. On **Approve**, the plan runs for real in one database transaction. Then PDFs are written, customer
   messages are sent, and Tally vouchers are queued.

---

## Quickstart (5 minutes)

Requirements: Python 3.10+, [uv](https://docs.astral.sh/uv/) (or pip), `ffmpeg` (for voice), and the
system libraries WeasyPrint needs for PDFs (`brew install pango` on macOS, `apt install libpango-1.0-0` on Debian/Ubuntu).

```bash
cd munim
uv venv && uv pip install -e '.[dev]'     # add ',voice' for local speech-to-text
cp .env.example .env                       # set ANTHROPIC_API_KEY

pytest                                     # 41 offline tests: no keys, no network
python -m munim.cli                        # chat in the terminal with the demo business
```

Things to try in the CLI:

```text
Verma Hardware ko 20 box Asian Paints white primer bhej do, rate 1450 lagana, aur 30 din ka udhaar
approve
Jin logon ka 45 din se upar payment pending hai, unko aaj reminder bhej do
Sharma ko 5 bag cement bhej do
Aaj 800 ka diesel dalwaya cash mein
Is mahine ka margin kitna raha aur kaunsa item dead stock pada hai?
/photo ~/Downloads/challan.jpg
/voice ~/Downloads/note.ogg
```

The demo data is about two months of real history, replayed through the same engine: 7 parties
(customers in UP, Gujarat and Tamil Nadu, one without a phone, one supplier), 7 items, sales,
payments, a purchase and expenses. Files go to `data/` (`invoices/`, `statements/`, `eway/`, `reports/`).

---

## Going live

### 1. WhatsApp

1. Create a Meta app with the **WhatsApp** product. Put the access token, phone number ID and app
   secret into `.env`.
2. Start the server and expose it publicly:
   ```bash
   uvicorn munim.whatsapp:app --port 8000
   ngrok http 8000                 # or cloudflared
   ```
3. In the Meta app, set the webhook to `https://<public-url>/webhook` with your `WHATSAPP_VERIFY_TOKEN`,
   and subscribe to **messages**.
4. Put the owner's number in `OWNER_PHONES`. Every other number is refused.

### 2. Message templates (needed before messaging customers)

WhatsApp only allows free-form messages within 24 hours of the customer's last message. Invoices and
reminders go to customers who haven't written to you, so they must be **approved templates**. Munim
ships 2 templates in 5 languages.

```bash
python -m munim.wa_templates show       # review the 10 payloads
python -m munim.wa_templates register   # needs WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_APP_ID
python -m munim.wa_templates status     # approval status per language
```

| Template | Header | Used for |
|---|---|---|
| `munim_invoice` | Invoice PDF | Sending a bill with a payment link |
| `munim_payment_reminder` | Statement PDF of pending bills | Udhaar reminders |

The languages are Hinglish (`en`), Hindi (`hi`), Gujarati (`gu`), Tamil (`ta`) and English (`en_US`),
picked per party. Both templates are submitted as **UTILITY**. Meta makes the final call on category.
The bodies follow WhatsApp's rules: no variable at the start or end, no two variables side by side,
values on a single line. The tests check this.

### 3. Voice

| Direction | Provider | Notes |
|---|---|---|
| **In** (voice note → text) | **Sarvam `saaras:v4`** when `SARVAM_API_KEY` is set | Built for Indian speech and code-mixing, detects the language automatically. Party and item names are sent as `keyterms`. Notes over 25 s are split into chunks |
| | **faster-whisper** (local, free) otherwise | `pip install -e '.[voice]'`. Use `WHISPER_MODEL=large-v3`. In testing, `small` heard "आठ सौ" (800) as "आज सो" |
| **Out** (P&L → voice note) | **Sarvam `bulbul:v3`** | Hindi, converted to a WhatsApp voice note (mono Opus). The script is a fixed template with the engine's numbers |

Transcription mistakes are why everything is a draft: the owner sees *"₹800 diesel"* before it's saved.

### 4. TallyPrime

On the shop PC, open Tally and turn on *F1 › Settings › Connectivity › TallyPrime acts as Server*
(port 9000). Then:

```bash
python -m munim.tally setup    # one time: Sales/Purchase GST, Output/Input CGST·SGST·IGST, Bank, expense ledgers
python -m munim.tally sync     # push pending vouchers; party ledgers (GSTIN, state) are created first
python -m munim.tally status   # how many vouchers are waiting

# Desktop agent pulling from the cloud bot (bot on a server, Tally in the shop):
python -m munim.tally sync --server https://your-munim-host --token $TALLY_SYNC_TOKEN

# No live connection? Export files for Gateway › Import:
python -m munim.tally export out   # → out-masters.xml, out-vouchers.xml
```

| Munim entry | Tally voucher |
|---|---|
| Sale | **Sales**: party Dr, Sales GST Cr, Output CGST/SGST or IGST Cr. Bill-wise *New Ref*, so udhaar shows in Tally's outstanding reports |
| Payment received | **Receipt**: Cash or Bank Dr, party Cr |
| Supplier bill | **Purchase**: Purchase GST Dr, Input tax Dr, supplier Cr (with the supplier's bill number) |
| Expense | **Payment**: expense ledger (Rent, Salary, Fuel…) Dr, Cash or Bank Cr |

Vouchers that Tally rejects keep Tally's exact error text and are retried up to 5 times. If the
company already uses different ledger names, rename them with the `TALLY_*` variables.

---

## GST notes

- **Invoices** carry seller and buyer GSTIN, HSN per line, taxable value, CGST + SGST (buyer in the
  same state) or IGST (buyer in another state, worked out from the GSTIN state codes), the total in
  words, and invoice numbers per financial year (`INV/2026-27/0001`). A buyer without a GSTIN gets an
  unregistered (B2C) invoice, and the draft warns about it.
- **Rounding**: tax is rounded half-up to the paisa, per line.

### E-way bills

**What they're for:** under GST, moving goods worth over **₹50,000** (bill value including GST) by
vehicle needs an e-way bill from the government portal. The driver carries its number, and officers
check it on the road. Without it the penalty is ₹10,000 or the tax amount, whichever is higher, and
the vehicle can be held. Some states set a different limit for moves within the state.

**What Munim does today:** on any bill over ₹50,000, or when asked, it fills in all the e-way bill
fields in the government (NIC) JSON format. That covers Part A (invoice, GSTINs, HSN, value) and
Part B when the vehicle number was said. The file is saved in `data/eway/`. **Munim does not submit it.**

**Ways to submit it:**

| Option | Cost | Status |
|---|---|---|
| Upload on ewaybillgst.gov.in › *Bulk Generation* (a few bills in one file, about 2 min a day) | Free | Planned. The file needs wrapping in the portal's bulk-upload format |
| Send the details to the transporter, who creates the e-way bill | Free | Planned |
| Automatic, through a GST service provider's API (Masters India, ClearTax, IRIS…) | Paid per bill or per year | Needs a provider account |

**E-invoices (IRN)** are only mandatory above ₹5 crore annual turnover, so most target users don't need them yet.

---

## Configuration

Everything is set through environment variables, or a `.env` file in the working directory (see `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | (none) | Claude API key (required) |
| `MUNIM_MODEL` / `MUNIM_EFFORT` | `claude-opus-5-5` / `low` | Model and reasoning effort for understanding messages |
| `BUSINESS_NAME`, `BUSINESS_GSTIN`, `BUSINESS_UPI`, `BUSINESS_ADDRESS`, `BUSINESS_PINCODE` | demo values | Printed on invoices, e-way bills and UPI links. The GSTIN's first 2 digits set your state |
| `OWNER_PHONES` | (none, which allows everyone) | WhatsApp numbers allowed to give orders. **Always set this in production** |
| `AUTO_APPROVE_BELOW` | `0` (off) | Save clean entries below this amount without asking |
| `EWAY_THRESHOLD` | `50000` | When an e-way bill is required |
| `DEAD_STOCK_DAYS` | `60` | No sale in this many days counts as dead stock |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` | (none) | WhatsApp Cloud API |
| `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_APP_ID` | (none) | Only for registering templates |
| `SARVAM_API_KEY` | (none) | Sarvam speech-to-text and voice replies |
| `STT_PROVIDER` | `auto` | `auto` (Sarvam if a key is set), `sarvam` or `whisper` |
| `WHISPER_MODEL` | `large-v3` | Local faster-whisper model |
| `TTS_MODEL` / `TTS_SPEAKER` / `TTS_LANGUAGE` | `bulbul:v3` / `shubh` / `hi-IN` | Voice for replies |
| `TALLY_URL` / `TALLY_COMPANY` | `http://localhost:9000` / (none) | Tally server and company |
| `TALLY_SYNC_TOKEN` | (none) | Shared secret between the cloud bot and the desktop sync agent |
| `TALLY_SALES_LEDGER`, `TALLY_PURCHASE_LEDGER`, `TALLY_CASH_LEDGER`, `TALLY_BANK_LEDGER`, `TALLY_OUTPUT_CGST` … | standard names | Match an existing Tally company's ledger names |
| `MUNIM_DATA_DIR` | `data` | Database, PDFs, e-way bills, charts |

---

## Testing

```bash
pytest                               # 41 offline tests, ~4 s, no keys or network
pytest tests/test_brain_live.py -v   # 8 live Claude tests (needs ANTHROPIC_API_KEY, costs a few cents)
```

| Suite | What it checks |
|---|---|
| `test_munim.py` | Every rupee figure against hand-calculated values from the demo history: GST splits, credit limit, overdue dues applied oldest-first, P&L, dead stock. Also: draft → approve/cancel, full rollback when one step fails, IGST and the e-way bill threshold, the "which Sharma?" question, auto-approve rules, fuzzy names in Hindi and English, confirmation words ("haan", "हाँ", "હા", "approve"…) |
| `test_integrations.py` | Expenses and net profit; every Tally voucher balances and uses Tally's debit/credit sign rule; sync against a fake Tally server, including error handling and retries; cancelled drafts never reach Tally; template rules; WhatsApp template payloads; text-to-speech output converts to a valid voice note; long voice notes are split for Sarvam |
| `test_brain_live.py` | Real Claude understanding: the Hinglish sale with rate and udhaar, spoken numbers ("pachas", "pandrah"), bulk reminders, P&L questions, **Gujarati** payment, **Tamil** sale, Hindi stock question, and not guessing between two Sharmas |

The live tests haven't been run yet. They need an API key; please run them before going live.

---

## Cost

Rough estimates on `claude-opus-5-5` at low effort. Check real numbers from `response.usage` on your own traffic.

| Message | Claude tokens (approx.) | Approx. cost |
|---|---|---|
| Voice or text instruction | ~2K in, ~0.5–1K out | ~₹2 |
| Bill photo | ~3–4K in, ~1K out | ~₹3–4 |
| "haan" / "approve" | no Claude call | ₹0 |

Speech (Sarvam) and WhatsApp conversation fees are extra; see their pricing pages. Local Whisper is
free but needs a decent CPU or GPU. For lower cost, set `MUNIM_MODEL=claude-sonnet-5-5` (about half
the price) and re-run the live tests to confirm quality holds.

---

## Status: what's verified and what isn't

| Area | Status |
|---|---|
| Bookkeeping engine, GST, ledger, stock, reports, PDFs, charts | ✅ Built and covered by offline tests |
| Reading Hinglish, Gujarati and Tamil, and bill photos, with Claude | ✅ Built · ⏳ live tests not run yet |
| WhatsApp webhook, buttons, media, templates | ✅ Built, payloads tested · ⏳ not tried on a live number |
| Template registration | ✅ Built · ⏳ Meta approval not tried |
| Local speech-to-text (faster-whisper) | ✅ Tested on real Hindi audio |
| Sarvam speech-to-text and text-to-speech | ✅ Built from current API docs, tested with fakes · ⏳ not tried with a real key |
| Tally sync | ✅ XML checked for balance and sign rules, tested against a fake Tally · ⏳ **not tried on a real Tally company** |
| E-way bill submission | ❌ JSON only, see [E-way bills](#e-way-bills) |

---

## Design choices

| Commonly suggested | Used here | Why |
|---|---|---|
| `instructor` | Anthropic SDK structured outputs (`messages.parse` + Pydantic) | The API itself enforces the schema, so there's no retry loop and one less dependency |
| LangGraph | `agent.py` state machine plus a `pending` table | The flow is understand → draft → approve → save; a framework isn't needed yet |
| Qwen2.5-VL for bills | Claude vision, same `Plan` schema | No GPU to host, and it reads handwritten bills. It can be swapped behind `Brain.read_bill` |
| IndicTrans2 | not needed | Claude reads Hinglish, Devanagari, Gujarati and Tamil directly |
| faster-whisper + silero-vad | ✅ (`vad_filter=True` *is* Silero VAD) | Free local option |
| Sarvam / Bhashini | ✅ Sarvam for speech in and out | Best accuracy on Indian accents |
| rapidfuzz | ✅ plus Indian-name normalization | Drops Shri, M/s, Co., Pvt; compares word stems; joins initials. So "sharma traders" finds "Shri Balaji Sharma Trading Co." and "RK Sharma" finds "R.K. Sharma Hardware" |
| WeasyPrint | ✅ | GST invoice and statement PDFs with UPI QR |
| pipecat | not yet | Only needed for live phone calls; WhatsApp voice notes don't need real-time audio |

---

## Project layout

```
munim/
├── munim/
│   ├── whatsapp.py      WhatsApp webhook, sending, media, Tally sync API
│   ├── cli.py           terminal chat (same flow as WhatsApp)
│   ├── agent.py         conversation state machine: draft → approve → save
│   ├── brain.py         Claude: message / photo → Plan
│   ├── schemas.py       the Plan schema (the only thing the AI produces)
│   ├── engine.py        bookkeeping: GST, ledger, stock, dues, expenses
│   ├── reports.py       P&L, dead stock, chart, spoken summary
│   ├── money.py         Decimal helpers, ₹ formatting, amount in words
│   ├── matching.py      fuzzy Indian party and item names
│   ├── documents.py     invoice / statement PDF, UPI link + QR, e-way bill JSON
│   ├── templates.py     WhatsApp message templates in 5 languages
│   ├── wa_templates.py  register templates with Meta
│   ├── stt.py / tts.py  speech in (Sarvam / Whisper) and out (Sarvam)
│   ├── tally.py         TallyPrime XML, sync agent, export
│   ├── db.py            SQLite schema
│   ├── seed.py          demo business with two months of history
│   └── config.py        settings from env / .env
├── tests/               offline + live tests
└── docs/                images used in this README
```

---

## Roadmap

- [ ] **E-way bills**: portal bulk-upload file, a WhatsApp to the transporter, then a GST service provider API
- [ ] **Run the live tests** with a real API key, a WhatsApp number, a Sarvam key and a Tally company
- [ ] **Item-wise Tally vouchers** (stock items), not just accounting entries
- [ ] **Payment matching** from UPI and bank webhooks, so bills are marked paid automatically
- [ ] **Multiple businesses**: one database per business and onboarding over WhatsApp
- [ ] **Razorpay payment links**, which are clickable everywhere, in place of `upi://`
- [ ] **Live phone calls** with pipecat, for owners who'd rather call than send voice notes
