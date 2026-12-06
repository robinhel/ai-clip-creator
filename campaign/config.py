"""Inställningar från .env och miljövariabler."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ENGINES = ("berget", "local")
# Hur Claude väljer klipp: candidates = ett anrop per kandidat (förval), full = ett anrop med hela transkriptet.
SELECTIONS = ("candidates", "full")
# Vem som svarar: abonnemang = claude -p med Robins abonnemang (förval, API:t vid fel), api = bara API:t.
AI_ENGINES = ("abonnemang", "api")
# faster-whisper-modellerna som går att välja, med ungefärlig storlek i GB (Hugging Face, Systran/faster-whisper-*).
LOCAL_MODELS = {"small": 0.5, "medium": 1.5, "large-v3": 3.0}
# Samma text överallt där Berget är valt men nyckeln saknas. Webben känner igen början "Berget key".
BERGET_MISSING = ("Berget key (BERGET_API_KEY) is missing, and Berget is chosen for transcription. Add the key "
                  "under Settings, or choose Local under Settings > Transcription to transcribe on this computer "
                  "for free.")

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv finns i requirements
    load_dotenv = None


@dataclass
class Settings:
    """Allt verktyget behöver veta om var filer ligger och vad som får kosta."""

    root: Path
    anthropic_api_key: str = ""
    review_model: str = "claude-haiku-5-5"
    budget_month_usd: float = 200.0
    budget_day_usd: float = 10.0
    encoder: str = "libx264"  # libx264 | h264_nvenc | h264_videotoolbox
    selection: str = "candidates"  # candidates | full (campaign/hela_transkriptet.py)
    berget_api_key: str = ""
    transcribe_model: str = "Systran/faster-whisper-large-v3"  # KB-Whisper översätter engelska till svenska
    transcribe_engine: str = ""  # berget | local; tomt: berget om nyckeln finns, annars local
    local_whisper_model: str = "small"  # small | medium | large-v3
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = "http://127.0.0.1:8000/campaign/tiktok/callback/"
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_redirect_uri: str = "http://127.0.0.1:8000/campaign/youtube/callback/"
    instagram_app_id: str = ""  # Meta-appens id (Facebook Login, campaign/instagram.py)
    instagram_app_secret: str = ""
    instagram_login_config_id: str = ""  # valfri: Facebook Login for Business vill ha config_id i stället för scope
    instagram_redirect_uri: str = "http://localhost:8000/campaign/instagram/callback/"
    web_url: str = "http://localhost:3000"  # dit TikTok- och YouTube-inloggningen leder tillbaka
    apify_token: str = ""  # för samla mat; tom: Apify hoppas över
    # Läses när Settings byggs, efter load_dotenv. Då gäller KLIPP_AI_ENGINE också i tester som bygger Settings direkt.
    ai_engine: str = field(default_factory=lambda: _choice("KLIPP_AI_ENGINE", AI_ENGINES, "abonnemang"))

    @property
    def claude_ready(self) -> bool:
        """Claude kan svara: API-nyckeln finns, eller abonnemanget är valt och claude -p finns.
        Abonnemanget är förval, så nyckeln är bara reserv."""
        if self.anthropic_api_key:
            return True
        from .ai_engine import claude_bin

        return self.ai_engine == "abonnemang" and claude_bin() is not None

    @property
    def engine(self) -> str:
        """Vem som transkriberar: valet i Settings, annars Berget om nyckeln finns och den lokala modellen om inte."""
        if self.transcribe_engine in ENGINES:
            return self.transcribe_engine
        return "berget" if self.berget_api_key else "local"

    @property
    def work_dir(self) -> Path:
        return self.root / "work"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def data_dir(self) -> Path:
        return self.root / "klippdata"

    @property
    def prices_path(self) -> Path:
        return self.root / "priser.yaml"

    @property
    def profiles_dir(self) -> Path:
        return self.root / "profiles"


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        raise SystemExit(f"{name} in .env must be a number, not {raw!r}")


def _choice(name: str, allowed: tuple[str, ...], default: str) -> str:
    """Ett av de tillåtna värdena. Ett okänt värde i .env ger standardvalet, så att appen ändå startar."""
    raw = os.environ.get(name, "").strip()
    return raw if raw in allowed else default


def _text(name: str, default: str) -> str:
    """Variabeln utan blanktecken runt. Saknas den, eller är den tom, gäller default."""
    return os.environ.get(name, "").strip() or default


def load_settings(root: str | Path | None = None) -> Settings:
    """Läs .env i projektmappen och bygg Settings."""
    root_path = Path(root or os.environ.get("KLIPP_ROOT") or Path.cwd()).resolve()
    if load_dotenv is not None:
        load_dotenv(root_path / ".env")
    return Settings(
        root=root_path,
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        review_model=os.environ.get("KLIPP_REVIEW_MODEL", "claude-haiku-5-5").strip(),
        budget_month_usd=_float("BUDGET_USD_PER_MONTH", 200.0),
        budget_day_usd=_float("BUDGET_USD_PER_DAY", 10.0),
        encoder=os.environ.get("KLIPP_ENCODER", "libx264").strip() or "libx264",
        selection=_choice("KLIPP_SELECTION", SELECTIONS, "candidates"),
        berget_api_key=os.environ.get("BERGET_API_KEY", "").strip(),
        transcribe_model=os.environ.get("KLIPP_TRANSCRIBE_MODEL", "").strip() or "Systran/faster-whisper-large-v3",
        transcribe_engine=_choice("TRANSCRIBE_ENGINE", ENGINES, ""),
        local_whisper_model=_choice("LOCAL_WHISPER_MODEL", tuple(LOCAL_MODELS), "small"),
        tiktok_client_key=os.environ.get("TIKTOK_CLIENT_KEY", "").strip(),
        tiktok_client_secret=os.environ.get("TIKTOK_CLIENT_SECRET", "").strip(),
        tiktok_redirect_uri=os.environ.get("TIKTOK_REDIRECT_URI", "").strip()
        or "http://127.0.0.1:8000/campaign/tiktok/callback/",
        youtube_client_id=os.environ.get("YOUTUBE_CLIENT_ID", "").strip(),
        youtube_client_secret=os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip(),
        youtube_redirect_uri=os.environ.get("YOUTUBE_REDIRECT_URI", "").strip()
        or "http://127.0.0.1:8000/campaign/youtube/callback/",
        instagram_app_id=os.environ.get("INSTAGRAM_APP_ID", "").strip(),
        instagram_app_secret=os.environ.get("INSTAGRAM_APP_SECRET", "").strip(),
        instagram_login_config_id=os.environ.get("INSTAGRAM_LOGIN_CONFIG_ID", "").strip(),
        instagram_redirect_uri=_text("INSTAGRAM_REDIRECT_URI", "http://localhost:8000/campaign/instagram/callback/"),
        web_url=os.environ.get("KLIPP_WEB_URL", "").strip().rstrip("/") or "http://localhost:3000",
        apify_token=os.environ.get("APIFY_TOKEN", "").strip(),
    )
