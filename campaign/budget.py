"""Budgetspärr: loggar vad varje AI-anrop kostar och stoppar vid taket.

Priserna ligger i priser.yaml så att du kan ändra dem utan att röra koden.
Spärren här är ett extra skydd. Sätt också en utgiftsgräns i Claude Console.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

LONG_PROMPT_TOKENS = 100_000  # Haiku 5.5 kostar mer över den här gränsen
FALLBACK_PRICE = {"input": 8.0, "output": 40.0}  # okänd modell räknas dyrt, inte billigt
NEW_COLUMNS = {
    "run_id": "INTEGER",
    "engine": "TEXT NOT NULL DEFAULT 'api'",
    "session_id": "INTEGER",  # kampanjsessionen som gjorde anropet, annars NULL
}
INSERT = (
    "INSERT INTO usage (ts, model, purpose, input_tokens, output_tokens,"
    " cache_read, cache_write, usd, run_id, engine, session_id)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?)"
)

# Körningen som pågår i den här tråden eller uppgiften. Budget byggs nytt per anrop,
# så run_id kan inte ligga på objektet.
current_run_id: ContextVar[int | None] = ContextVar("current_run_id", default=None)


@contextmanager
def run_scope(run_id: int | None) -> Iterator[None]:
    """Alla anrop inne i blocket loggas med run_id."""
    token = current_run_id.set(run_id)
    try:
        yield
    finally:
        current_run_id.reset(token)


# Kampanjsessionen som gjorde anropet (campaign.kampanjsession_api.SessionGuard). Ramen läses vid varje kontroll, så
# att ett jobb som redan kör följer en ändrad ram. None för webben och allt annat: då gäller bara månadens och
# dygnets tak.
current_session: ContextVar[int | None] = ContextVar("current_session", default=None)


@contextmanager
def session_scope(session_id: int) -> Iterator[None]:
    """Alla anrop inne i blocket räknas på sessionen och stoppas när dess ram är slut."""
    token = current_session.set(session_id)
    try:
        yield
    finally:
        current_session.reset(token)


class BudgetExceeded(RuntimeError):
    """Månads- eller dagstaket, eller kampanjsessionens ram, är nått. Inga fler AI-anrop görs."""

    advice = "Wait until the cap resets, or raise it in .env."


class SessionFrameExceeded(BudgetExceeded):
    """Kampanjsessionens ram är slut eller inte godkänd. Ramen höjs i appen, inte i .env."""

    advice = "The session proposes a cost frame, and Robin approves it on the card on the app's start page."


class SessionFrameUnreadable(SessionFrameExceeded):
    """Ramen går inte att läsa just nu, till exempel för att databasen är låst. Anropet stoppas ändå."""

    advice = "The call was stopped. Try again in a minute."


class Budget:
    def __init__(
        self,
        db_path: Path,
        prices_path: Path,
        month_cap_usd: float,
        day_cap_usd: float,
        now=None,
    ):
        self.db_path = Path(db_path)
        self.month_cap = month_cap_usd
        self.day_cap = day_cap_usd
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.prices = self._load_prices(Path(prices_path))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS usage (
                    ts TEXT, model TEXT, purpose TEXT,
                    input_tokens INTEGER, output_tokens INTEGER,
                    cache_read INTEGER, cache_write INTEGER, usd REAL)"""
            )
            have = {row[1] for row in db.execute("PRAGMA table_info(usage)")}
            for name, kind in NEW_COLUMNS.items():
                if name not in have:
                    try:
                        db.execute(f"ALTER TABLE usage ADD COLUMN {name} {kind}")
                    except sqlite3.OperationalError as error:  # en annan tråd hann först
                        if "duplicate column" not in str(error):
                            raise

    @staticmethod
    def _load_prices(path: Path) -> dict:
        if not path.exists():
            return {"models": {}, "default": FALLBACK_PRICE}
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data.setdefault("models", {})
        data.setdefault("default", FALLBACK_PRICE)
        return data

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def cost(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cache_read: int = 0,
        cache_write: int = 0,
    ) -> float:
        """Kostnad i dollar för ett anrop."""
        price = self.prices["models"].get(model, self.prices["default"])
        prompt_tokens = input_tokens + cache_read + cache_write
        if prompt_tokens > LONG_PROMPT_TOKENS and "over_100k" in price:
            price = {**price, **price["over_100k"]}
        per_token = 1_000_000
        return (
            input_tokens * price["input"]
            + output_tokens * price["output"]
            + cache_read * price.get("cache_read", price["input"])
            + cache_write * price.get("cache_write", price["input"])
        ) / per_token

    def record(
        self,
        model: str,
        purpose: str,
        input_tokens: int,
        output_tokens: int,
        cache_read: int = 0,
        cache_write: int = 0,
        *,
        engine: str = "api",
    ) -> float:
        """Spara ett anrop i loggen. Returnerar kostnaden i dollar.
        Anrop via abonnemanget kostar 0 dollar men loggas med sina tokens."""
        usd = (
            self.cost(model, input_tokens, output_tokens, cache_read, cache_write)
            if engine == "api"
            else 0.0
        )
        self._insert(
            model, purpose, input_tokens, output_tokens, cache_read, cache_write, usd, engine
        )
        return usd

    def _insert(
        self,
        model: str,
        purpose: str,
        input_tokens: int,
        output_tokens: int,
        cache_read: int,
        cache_write: int,
        usd: float,
        engine: str = "api",
    ) -> None:
        row = (self._now().isoformat(), model, purpose, input_tokens, output_tokens)
        row += (cache_read, cache_write, usd, current_run_id.get(), engine, current_session.get())
        with self._db() as db:
            db.execute(INSERT, row)

    def audio_price(self, model: str) -> float | None:
        """Oppers pris per minut ljud för modellen, från transcription i priser.yaml. None om det inte står där."""
        price = (self.prices.get("transcription") or {}).get(model)
        return None if price is None else float(price)

    def record_audio(self, model: str, minutes: float) -> float:
        """Spara en transkribering via Opper. Priset per minut ljud står under transcription i priser.yaml.
        En modell som inte står där kostar 0, eftersom priset inte är känt."""
        usd = minutes * (self.audio_price(model) or 0.0)
        self._insert(model, "transkribering", 0, 0, 0, 0, usd)
        return usd

    def record_apify(self, usd: float, purpose: str) -> float:
        """Spara en Apify-körning. Den räknas mot samma månad och dygn som Claude."""
        self._insert("apify", purpose, 0, 0, 0, 0, usd)
        return usd

    def left(self) -> float:
        """Det som är kvar innan månadens eller dygnets tak eller kampanjsessionens ram nås, det minsta."""
        left = min(self.month_cap - self.spent_month(), self.day_cap - self.spent_today())
        session = current_session.get()
        if session is None:
            return left
        return min(left, self._frame(session) - self.session_cost(session))

    def _spent(self, prefix: str) -> float:
        with self._db() as db:
            row = db.execute(
                "SELECT COALESCE(SUM(usd), 0) FROM usage WHERE engine = 'api' AND ts LIKE ?",
                (prefix + "%",),
            ).fetchone()
        return float(row[0])

    def spent_month(self) -> float:
        return self._spent(self._now().strftime("%Y-%m"))

    def spent_today(self) -> float:
        return self._spent(self._now().strftime("%Y-%m-%d"))

    def check(self) -> None:
        """Kasta BudgetExceeded om något tak är nått, eller kampanjsessionens ram."""
        month, day = self.spent_month(), self.spent_today()
        if month >= self.month_cap:
            raise BudgetExceeded(
                f"The monthly cap is reached: {month:.2f} of {self.month_cap:.2f} dollars."
            )
        if day >= self.day_cap:
            raise BudgetExceeded(
                f"The daily cap is reached: {day:.2f} of {self.day_cap:.2f} dollars."
            )
        if (session := current_session.get()) is not None:
            self.check_frame(session)

    def _frame(self, session_id: int) -> float:
        """Ramen som Robin har godkänt, som den är nu. En stängd session har sin kvar, för jobb som redan kör.
        klipp.db ligger bredvid budget.db; kampanjsession.py äger tabellen, men importerar den här modulen."""
        try:
            with closing(sqlite3.connect(self.db_path.with_name("klipp.db"), timeout=30)) as db:
                row = db.execute(
                    "SELECT budget_usd FROM campaign_sessions WHERE id = ?", (session_id,)
                ).fetchone()
        except sqlite3.Error as error:
            log.warning("Ramen för kampanjsession %s går inte att läsa: %s", session_id, error)
            row = None
        if row is None:
            raise SessionFrameUnreadable("The campaign session's cost frame cannot be read.")
        return float(row[0])

    def check_frame(self, session_id: int) -> None:
        """Kasta SessionFrameExceeded om kampanjsessionens ram inte är godkänd eller är slut."""
        cap = self._frame(session_id)
        if cap <= 0:
            raise SessionFrameExceeded("The campaign session has no approved cost frame.")
        spent = self.session_cost(session_id)
        if spent >= cap:
            raise SessionFrameExceeded(
                f"The campaign session's cost frame is spent: {spent:.2f} of {cap:.2f} dollars."
            )

    def session_cost(self, session_id: int) -> float:
        """Kampanjsessionens kostnad i dollar, alla månader."""
        with self._db() as db:
            row = db.execute(
                "SELECT COALESCE(SUM(usd), 0) FROM usage WHERE session_id = ?", (session_id,)
            ).fetchone()
        return float(row[0])

    def run_cost(self, run_id: int) -> dict:
        """Kostnaden för en körning: summan i dollar (allt) och antal Claude-anrop per motor.
        Transkribering och Apify kostar men räknas inte som anrop."""
        with self._db() as db:
            rows = db.execute(
                "SELECT engine, SUM(purpose != 'transkribering' AND model != 'apify'),"
                " COALESCE(SUM(usd), 0) FROM usage WHERE run_id = ? GROUP BY engine",
                (run_id,),
            ).fetchall()
        calls = {"api": 0, "abonnemang": 0} | {engine: n for engine, n, _ in rows}
        return {"usd": float(sum(u for *_, u in rows)), "calls": calls}

    def summary(self) -> dict:
        with self._db() as db:
            rows = db.execute(
                "SELECT purpose, COUNT(*), SUM(usd) FROM usage WHERE ts LIKE ? GROUP BY purpose",
                (self._now().strftime("%Y-%m") + "%",),
            ).fetchall()
        return {
            "month_usd": self.spent_month(),
            "month_cap_usd": self.month_cap,
            "today_usd": self.spent_today(),
            "day_cap_usd": self.day_cap,
            "by_purpose": {p: {"calls": n, "usd": float(u)} for p, n, u in rows},
        }


def budget_from_settings(settings) -> Budget:
    """Bygg spärren från Settings (campaign.config.load_settings)."""
    return Budget(
        settings.data_dir / "budget.db",
        settings.prices_path,
        settings.budget_month_usd,
        settings.budget_day_usd,
    )
