# Prompt till Claude Code: fas 0

Klistra in texten nedan i Claude Code i repot ai-clip-creator.

```
Läs docs/plan/README.md, docs/plan/plan-ogonblickssok-och-klipp-sjalv.md och docs/plan/blueprint-editing-fliken.md. De är planen för de kommande faserna. Läs också ARCHITECTURE.md och CLAUDE.md.

Bygg nu bara fas 0 i planen. Jobba på en ny gren från dev, skriv tester för allt och kör ruff, mypy och testerna innan du är klar. Committa mappen docs/plan/ i samma gren. Öppna sedan en PR mot dev.

Fas 0 har tre delar:

1. Kostnad per körning
- Lägg till kolumnen run_id i tabellen usage i klippdata/budget.db (campaign/budget.py), med en migrering för befintliga databaser.
- Sätt run_id för alla Claude-, Berget- och Apify-anrop inom en körning, till exempel med en contextvar som sätts i run_campaign_vod och make_clips.
- Lägg till ett API-anrop för kostnad per körning och visa summan på körningssidan i webben.

2. Riktig förklaring av poängen
- _build_signal_breakdown i src/clipsmith/api/worker.py delar i dag poängen lika mellan signalerna. Låt den använda de verkliga bidragen per signal (Twitch-klipp, !clip, chattäthet, hype-ord, ljud, bildbyten).
- Spara bidragen per kandidat i candidates.json om de inte redan finns där.

3. Brytare för AI-motorn
- Ny inställning KLIPP_AI_ENGINE med värdena abonnemang (förval) och api.
- abonnemang kör Claude Code CLI (claude -p) som underprocess, inloggad med mitt eget Claude-abonnemang. Prompten skickas på stdin och svaret läses som JSON. Kontrollera de exakta flaggorna med claude --help i stället för att gissa. Läs aldrig ut inloggningsnyckeln och använd den aldrig mot API:t.
- Bilder (bildgranskningen och llm.frames) sparas som filer som claude -p får läsa.
- Både Brain.ask i campaign/brain.py och AnthropicProvider i src/clipsmith/llm/anthropic_provider.py ska gå via brytaren.
- Om claude -p ger fel eller abonnemangets gräns är nådd går anropet till API:t. Budgettaket gäller bara API-delen, och BudgetExceeded får aldrig försökas om.
- Logga motorn (abonnemang eller api) för varje anrop i tabellen usage.

Ändra inget utöver fas 0. Uppdatera ARCHITECTURE.md och CLAUDE.md där de beskriver det du har ändrat. Avsluta med en kort lista över vad som är klart och vad som behöver testas för hand.
```

## Nästa faser

När fas 0 är klar räcker det att skriva till exempel:

```
Bygg fas 1 enligt docs/plan/plan-ogonblickssok-och-klipp-sjalv.md. Samma arbetssätt som i fas 0: ny gren från dev, tester, ruff, mypy, PR mot dev.
```
