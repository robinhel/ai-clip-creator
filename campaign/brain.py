"""Tunt lager runt Claude: claude -p med abonnemanget först (KLIPP_AI_ENGINE), annars API:t via budgetspärren."""

from __future__ import annotations

import json
import logging

from . import ai_engine
from .budget import Budget
from .config import Settings

log = logging.getLogger(__name__)


class Brain:
    """Ställer en fråga till Claude och får tillbaka ett svar i ett bestämt format."""

    def __init__(self, settings: Settings, budget: Budget, client=None):
        self.settings = settings
        self.budget = budget
        self._client = client
        self.last_usd = 0.0  # vad det senaste anropet kostade

    @property
    def available(self) -> bool:
        return self._client is not None or self.settings.claude_ready

    def _get_client(self):
        if self._client is None:
            import anthropic  # importeras först här så att resten fungerar utan paketet

            self._client = anthropic.Anthropic(api_key=self.settings.anthropic_api_key)
        return self._client

    def ask(
        self,
        *,
        purpose: str,
        model: str,
        system: str,
        content,
        schema: dict,
        max_tokens: int = 1024,
        force_tool: bool = True,
    ) -> dict:
        """Skicka text eller bilder till Claude. Svaret följer `schema`.

        force_tool=False låter modellen välja verktyget själv (tool_choice auto), för modeller som inte tar ett
        tvingat verktyg, som Sonnet 5.5. Svarar den med text läses det första JSON-objektet i texten.
        Med abonnemang (och utan injicerad client) provas claude -p först. Taket gäller bara API:t.
        Kastar BudgetExceeded före API-anropet om ett tak är nått, och CliFailed när claude -p
        misslyckas och nyckeln saknas.
        """
        if self._client is None and self.settings.ai_engine == "abonnemang":
            try:
                data = ai_engine.run_claude(model=model, system=system, content=content, schema=schema)
            except ai_engine.CliFailed as exc:
                if not self.settings.anthropic_api_key:
                    raise  # ingen nyckel: API:t kan inte ta över
                log.warning("claude -p misslyckades (%s), frågan går till API:t: %s", purpose, exc)
            else:
                tokens = ai_engine.usage_tokens(data)
                self.budget.record(model, purpose, **tokens, engine="abonnemang")
                self.last_usd = 0.0
                return dict(data["structured_output"])
        self.budget.check()
        response = self._get_client().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            tools=[
                {
                    "name": "svar",
                    "description": "Lämna svaret i exakt det här formatet.",
                    "input_schema": schema,
                }
            ],
            tool_choice={"type": "tool", "name": "svar"} if force_tool else {"type": "auto"},
        )
        usage = response.usage
        self.last_usd = self.budget.record(
            model,
            purpose,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        )
        for block in response.content:
            if getattr(block, "type", "") == "tool_use":
                return dict(block.input)
        text = "".join(getattr(block, "text", "") for block in response.content)
        if not force_tool and "{" in text:
            try:
                return dict(json.JSONDecoder().raw_decode(text[text.index("{"):])[0])
            except ValueError:
                pass
        raise RuntimeError("Claude svarade utan strukturerat svar.")
