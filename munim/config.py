import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        value = value.split(" #", 1)[0]  # inline comments
        if sep and not key.strip().startswith("#") and value.strip():
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _env_list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.getenv("MUNIM_DATA_DIR", "data"))
    model: str = os.getenv("MUNIM_MODEL", "claude-opus-5-5")
    effort: str = os.getenv("MUNIM_EFFORT", "low")  # extraction is easy; keep voice replies fast

    # The business running this bot (seller details printed on invoices / e-way bills)
    business_name: str = os.getenv("BUSINESS_NAME", "Gupta Building Materials")
    business_gstin: str = os.getenv("BUSINESS_GSTIN", "09ABCDE1234F1Z5")  # 09 = Uttar Pradesh
    business_upi: str = os.getenv("BUSINESS_UPI", "guptabm@okaxis")
    business_address: str = os.getenv("BUSINESS_ADDRESS", "Shop 12, Transport Nagar, Lucknow")
    business_pincode: str = os.getenv("BUSINESS_PINCODE", "226012")

    # Only these WhatsApp numbers may give orders (E.164 without '+'); empty = allow all (dev only)
    owner_phones: list[str] = field(default_factory=lambda: _env_list("OWNER_PHONES"))

    # WhatsApp Cloud API
    wa_token: str = os.getenv("WHATSAPP_TOKEN", "")
    wa_phone_number_id: str = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    wa_verify_token: str = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    wa_app_secret: str = os.getenv("WHATSAPP_APP_SECRET", "")
    wa_graph_version: str = os.getenv("WHATSAPP_GRAPH_VERSION", "v21.0")

    # Speech: Sarvam (best for Indian accents, needs a key) or local faster-whisper
    sarvam_api_key: str = os.getenv("SARVAM_API_KEY", "")
    stt_provider: str = os.getenv("STT_PROVIDER", "auto")   # auto = sarvam if key set, else whisper
    whisper_model: str = os.getenv("WHISPER_MODEL", "large-v3")
    tts_model: str = os.getenv("TTS_MODEL", "bulbul:v3")
    tts_speaker: str = os.getenv("TTS_SPEAKER", "shubh")
    tts_language: str = os.getenv("TTS_LANGUAGE", "hi-IN")

    # TallyPrime (desktop sync agent)
    tally_url: str = os.getenv("TALLY_URL", "http://localhost:9000")
    tally_company: str = os.getenv("TALLY_COMPANY", "")
    tally_sales_ledger: str = os.getenv("TALLY_SALES_LEDGER", "Sales GST")
    tally_purchase_ledger: str = os.getenv("TALLY_PURCHASE_LEDGER", "Purchase GST")
    tally_cash_ledger: str = os.getenv("TALLY_CASH_LEDGER", "Cash")
    tally_bank_ledger: str = os.getenv("TALLY_BANK_LEDGER", "Bank Account")

    # WhatsApp Business Account + app id, only needed to register message templates
    wa_business_account_id: str = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
    wa_app_id: str = os.getenv("WHATSAPP_APP_ID", "")

    # GST rule: e-way bill mandatory above this consignment value (incl. tax)
    eway_threshold: float = float(os.getenv("EWAY_THRESHOLD", "50000"))

    # Trust ladder: plans moving less than this many rupees, with no warnings, skip the approve step.
    # 0 = always ask (default). Owners typically turn on 10000 after a few weeks.
    auto_approve_below: float = float(os.getenv("AUTO_APPROVE_BELOW", "0"))

    dead_stock_days: int = int(os.getenv("DEAD_STOCK_DAYS", "60"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "munim.db"

    @property
    def business_state_code(self) -> str:
        return self.business_gstin[:2]


settings = Settings()
