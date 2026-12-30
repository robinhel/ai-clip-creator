# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

### Python Backend
```bash
pip install -e ".[dev]"                        # Install with dev extras
pip install -e ".[vision]"                     # Optional: OpenCV for webcam detection
pip install -e ".[server]"                     # FastAPI + uvicorn
pip install -e ".[dev,server,observability]"   # Full stack incl. OTel + Prometheus

clipsmith serve                    # Start FastAPI server
clipsmith process path/to/video.mp4
clipsmith run-vod <vod_id>
clipsmith watch                    # Daemon mode

python -m pytest tests/ -q         # Run all tests (e2e skipped by default)
python -m pytest tests/unit -q     # Unit tests only
python -m pytest tests/ -q --run-e2e  # Include full pipeline e2e tests

ruff check src tests               # Lint
ruff format src tests              # Format
mypy src                           # Type check
```

### Frontend (web/)
```bash
pnpm install
pnpm dev          # Next.js dev server (port 3000)
pnpm build
pnpm cy:open      # Cypress interactive
pnpm storybook    # Storybook (port 6006)
```

> **Windows note:** Cypress Electron binary fails in sandboxed shells — run Cypress commands locally in your own terminal, not via Claude Code tools.

## Architecture

### System Overview

Clipsmith converts Twitch VODs (or local MP4s) into vertical 9:16 short-form clips using a 6-stage pipeline orchestrated by `pipeline.py`. It exposes a FastAPI REST API consumed by a Next.js dashboard.

```
src/clipsmith/         Python backend (package)
web/                   Next.js 16 dashboard
tests/                 unit / integration / smoke / e2e
.github/workflows/     CI (lint, tests and security run at the same time), E2E dispatch
```

### 6-Stage Pipeline (`src/clipsmith/pipeline.py`)

`process_vod()` runs sequentially; each stage writes a checkpoint file so `--resume` can skip completed work:

1. **Download** — `twitch-dl` subprocess → `work/<vod_id>/<vod_id>.mp4`
2. **Detect webcam** — OpenCV Haar cascade → `webcam_rect.json` (optional)
3. **Transcribe** — `faster-whisper` with parallel chunking → `transcript.json`
4. **Chat** — GQL replay download → `chat.json`
5. **Candidates** — 5-signal scoring (existing Twitch clips 25 × log10(1 + views), capped at existing_clip_boost (100), !clip commands +25, chat density peaks, hype keywords +20, audio energy RMS +15); deduped within 60s → `candidates.json`
6. **LLM selection** — Top-N candidates sent to LLM → `picks.json`; then FFmpeg renders → `out/<vod_id>/`

### Package Layout

| Package | Responsibility |
|---|---|
| `cli/` | Typer CLI commands (entry: `clipsmith.cli:app`) |
| `pipeline.py` | Orchestrates 6 stages, checkpoint system |
| `api/` | FastAPI app, routes, deps, background worker |
| `twitch/` | Helix API client, VOD downloader, chat replay, watcher daemon |
| `transcription/` | faster-whisper wrapper with chunked parallel processing |
| `candidates/` | 5-signal candidate detection and scoring |
| `selection/` | LLM provider calls and result filtering |
| `rendering/` | FFmpeg clip cutting, captions (ASS), 9:16 reframing |
| `llm/` | Provider abstraction (Anthropic, OpenAI, Ollama) behind `ClipPicker` Protocol |
| `models/` | Pure dataclasses — `Transcript`, `CandidateMoment`, `ChatMessage`, `Video`, `Clip` |
| `config/` | Pydantic schemas (`AppConfig` + sub-models), YAML + `.env` loaders |
| `db/` | SQLAlchemy ORM: `Run`, `Clip`, `PipelineEvent` (SQLite) |
| `cloud/` | Azure Container Instances lifecycle + Google Drive upload |
| `publish/` | YouTube OAuth2 upload |
| `telemetry.py` | OTel tracer/meter init + Prometheus instruments; no-op fallbacks when `[observability]` not installed |

### FastAPI API (`src/clipsmith/api/`)

- `app.py` — App factory with lifespan (config load, DB init, OTel FastAPI instrumentation), CORS
- `routes/runs.py` — POST /runs (validates `vod_id` regex), GET list/detail
- `routes/clips.py` — GET clips per run, PATCH approve/title (increments CLIPS_APPROVED/REJECTED)
- `routes/stream.py` — SSE progress stream (`/runs/{id}/progress`)
- `routes/files.py` — Clip file downloads
- `routes/health.py` — GET /health, GET /metrics (Prometheus scrape), GET /stats (JSON run counts)
- `deps.py` — `get_db()` session, `verify_api_key()` header check
- `worker.py` — `BackgroundTasks` runner; OTel stage spans + STAGE_DURATION histogram; RUNS_TOTAL counter

### Next.js Dashboard (`web/`)

- `app/api/[...path]/route.ts` — **Server-side API proxy**: forwards all methods to FastAPI and injects `X-Api-Key` from `process.env.API_KEY` (not exposed to the browser)
- `lib/api.ts` — Two base URLs: `PROXY=/api` for JSON calls (through proxy), `DIRECT=NEXT_PUBLIC_API_BASE` for SSE and file downloads
- `lib/types.ts` — `Run`, `Clip`, `PipelineEvent`, `RunStatus`, `RunCreate`
- `app/page.tsx` — Dashboard: polls runs every 5s while any run is active

### LLM Provider Pattern

`llm/` uses a `ClipPicker` Protocol so backends are swappable. The Anthropic provider (default) uses **prompt caching** — the system prompt and stream context are cached per VOD to reduce cost. Configured via `config.yaml` `llm.provider`.

### Test Organization

Tests use four pytest markers gating test scope:

- `unit` — No I/O, fast
- `integration` — Mocked external services or subprocesses
- `smoke` — CLI runner or real YAML/config parsing
- `e2e` — Full pipeline against real infrastructure (skipped by default; requires `--run-e2e`)

### Configuration

`config.yaml` controls runtime behavior (clip bounds, LLM provider/model, transcription model, candidate weights, caption/reframe settings). `load_config()` reads YAML; `load_secrets()` reads `.env` via pydantic-settings. Copy `.env.example` → `.env` to set API keys.

### Observability Stack

`src/clipsmith/telemetry.py` is the single init point. Import it once (side-effect) at server startup — `api/app.py` does this via `from ..telemetry import tracer`.

| Instrument | Type | Labels |
|-----------|------|--------|
| `clipsmith_runs_total` | Prometheus Counter | `status` (done/failed) |
| `clipsmith_clips_approved_total` | Prometheus Counter | — |
| `clipsmith_clips_rejected_total` | Prometheus Counter | — |
| `clipsmith_stage_duration_seconds` | Prometheus Histogram | `stage` |
| `clipsmith_llm_call_duration_seconds` | Prometheus Histogram | `provider` |
| `clipsmith.llm.calls_total` | OTel Counter | `provider`, `outcome` |
| `clipsmith.llm.call_duration_seconds` | OTel Histogram | `provider` |

Local dev stack (Prometheus + Grafana + Jaeger):
```bash
docker compose -f docker-compose.observability.yml up -d
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 clipsmith serve
# Prometheus: http://localhost:9090
# Jaeger:     http://localhost:16686
# Grafana:    http://localhost:3001  (admin / $GRAFANA_ADMIN_PASSWORD, default: admin)
```

Production: set `APPLICATIONINSIGHTS_CONNECTION_STRING` to forward traces to Azure Monitor.

### CI Pipeline

`.github/workflows/ci.yml`: lint (ruff + mypy), tests (pytest, no e2e) and security (bandit + pip-audit) run at the same time, tests_campaign is split into 4 jobs with pytest-split, each in parallel with pytest-xdist, and the job tests waits for all of them.

## Robins kampanjlager

Det här är Robins fork av clipsmith. Han bygger om den till ett verktyg som gör
kampanjklara klipp av Twitch-streams för Whop Content Rewards.

### Målet

Kampanjklara klipp som når 2 000 visningar, med några minuters eget arbete per klipp.
Fyra mått, se `docs/klipp/BYGGPLAN.md`: andel klipp över 2 000 visningar, engagemang,
träffar mot facit (minst 7 av 10) och Robins tid per postat klipp (under 5 minuter).

### Så är koden uppdelad

- `src/clipsmith/` är originalet: hämta VOD, transkribera, signaler, välja, klippa.
- `campaign/` är Robins eget lager: kampanjprofil, overlay och text, caption,
  regelkontroll, bildgranskning, godkänn-kö, klipplogg, budgetspärr.
- `tests_campaign/` testar `campaign/`. clipsmiths egna tester ligger i `tests/`.
- `docs/klipp/OMBYGGNAD.md` listar vad som ska byggas om i clipsmith, med fil och funktion.

Lägg ny egen kod i `campaign/` när det går. Ändra i `src/clipsmith/` bara när
uppgiften kräver det, så att `git pull upstream` fortsätter fungera.

### Regler

- Checka aldrig in `.env`. Skriv aldrig ut API-nycklar i terminalen eller i svar.
- Alla Claude-anrop ska gå via `campaign.brain.Brain` eller logga i
  `campaign.budget.Budget`. Budgeten är 200 USD i månaden.
- `KLIPP_AI_ENGINE` väljer motor. `abonnemang` är förval och kör `claude -p` med Robins
  abonnemang (`campaign/ai_engine.py`). Ger det fel går anropet till API:t. `api` använder bara API:t.
- Varje anrop loggas i tabellen `usage` med motor (`engine`) och körning (`run_id`).
- Budgettaket räknar bara API-anrop. Abonnemangets anrop loggas med tokens och 0 USD.
- Underprocessen `claude -p` får aldrig `ANTHROPIC_*` eller `CLAUDE*` i miljön.
- Kör de testfiler i `tests_campaign/` som berör ändringen efter varje ändring i `campaign/`,
  och `python -m pytest tests/unit -q` efter ändringar i `src/clipsmith/`.
- Kör tester, `clipsmith` och `python -m campaign` med låg prioritet:
  `taskpolicy -b nice -n 10 python -m pytest tests_campaign/test_x.py -q`.
  Då körs de bara på sparkärnorna och datorn blir inte så varm.
- Nya ffmpeg-anrop som kodar video får `-threads 4`.
- Kör bara de tester som berör ändringen. Kör en testsvit i taget.
- Kör aldrig hela `tests_campaign` lokalt. Den tar över en timme och kan hänga.
  "Hela paketet på slutet" betyder här alla berörda testfiler, inte hela sviten.
  Hela sviten körs av CI efter push.
- Använd inte `cloud:`-delen i clipsmiths `config.yaml` eller `clipsmith cloud`.
  Originalets config har en incheckad inloggningsuppgift där. Ta bort den delen i forken.
- Ett klipp får inte postas utan att regelkontrollen är grön och Robin har sagt ja.
- Använd bara material som kampanjen tillåter. Har kampanjen en Twitch-kanal: bara streamerns egna streams.

### Kampanjsession

- Robin skriver `/kampanj` för en ny kampanj, eller `/kampanj namn` för att fortsätta. Uppdraget är skillen `.claude/skills/kampanj/SKILL.md`.
- Minnet och låset per kampanj, profil och konto finns i `klipp.db` (`campaign/kampanjsession.py`), inte i filer eller i chatten.
- Robin godkänner en kostnadsram per kampanj i appen. Sessionen får bara föreslå den. En godkänd ram räknas som hans ja till betalda verktyg, och appen stoppar dem när ramen är slut.
- Att posta kräver alltid Robins ja.

### Så vill Robin ha svar

- Enkel och rak svenska. Förklara facktermer kort.
- Börja med en rad **Viktigt:** som säger svaret eller vad han ska göra.
- Korta stycken. Numrerade steg under **Att göra:** när han ska göra något.

### Kommandon

```bash
clipsmith run-vod <VOD-id> --config config.timmy.yaml   # hämta, transkribera, välja, klippa
python -m campaign finish <VOD-id> --profile skiimasktimmy --game "Spelets namn" # overlay, text, caption, kontroll
python -m campaign approve                                # ja eller nej per klipp
python -m campaign posted <klipp-id> <länk>               # logga att klippet är postat
python -m campaign stats <klipp-id> --views 2500 --likes 30
python -m campaign status                                 # klipplogg, att göra, budget
python -m campaign facit facit/<fil>.yaml                 # träffar mot facit
python -m campaign check-setup --profile skiimasktimmy     # ffmpeg, nyckel, profil
```
