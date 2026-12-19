# AGENTS.md — AI Collaboration Guide (Antigravity / Codex)

This repository implements **AeroPattern (航班执飞规律雷达)**, a local-first web application for aviation enthusiasts (飞友) and passengers to inspect historical aircraft types per flight number, compare widebody rates across routes, track registrations & special liveries, auto-collect free live ADS-B data, and run multi-model AI analysis.

## Architecture Principles (Keep These Intact)

1. **Zero-Build Frontend**: FastAPI serves `frontend/index.html` and static assets (`/static/*`) directly. Do **not** introduce a mandatory Node/Webpack/Vite build step unless explicitly requested by the user. Local ECharts is vendored at `frontend/vendor/echarts.min.js`.
2. **Dual-Theme Support**: `frontend/css/styles.css` defines `[data-theme="dark"]` and `[data-theme="light"]`. Every new UI component and ECharts chart must read theme CSS variables / `AeroCharts.themeTokens()` so dark/light toggling always looks clean.
3. **Deterministic Analytics First, LLM Second**: All percentages, widebody rates, day-of-week heatmaps, swap rates, streaks, and change-point alerts are computed deterministically in `backend/services/analytics.py`. Never rely on an LLM to count raw flight rows.
4. **Honest Data Provenance**: Every row in `flight_records` carries a `source` (`demo`, `adsb_lol`, `manual_import`, `ai_vision_import`, `variflight`, `aerodatabox`, `fr24`). `SOURCE_PRIORITY` in `backend/database.py` ensures real data overrides `demo` and `demo` never overwrites real data.
5. **Local-Only Secrets**: API keys are stored only in `data/settings.json` (git-ignored) or `.env` (git-ignored). Never hardcode or commit credentials.
6. **Zero-Idle-RAM Scheduled Collection**: `collect_once.py` is designed as a short-lived CLI job invoked by Windows Task Scheduler (`install_auto_collect.bat`), exiting immediately after writing hits to SQLite.

## Repository Layout

- `backend/main.py` — FastAPI app entrypoint & static frontend mounting
- `backend/config.py` — Local settings loader/saver with secret masking
- `backend/database.py` — SQLite schema (`flight_records`, `aircraft_fleet`, `watchlist`, `collection_logs`, `ai_reports`, `callsign_route_cache`), upsert helpers, and rolling `prune_old_records(retention_days=30)` cleanup
- `backend/aviation_ref.py` — Airline IATA/ICAO codes, aircraft normalization & widebody classification, major airport metadata
- `backend/seed_data.py` — Special livery reference fleet (`aircraft_fleet`), default watchlist, plus optional demo generator (disabled by default so the app runs on 100% real data)
- `backend/services/providers.py` — Free paced `AdsbLolProvider` (with automatic `opendata.adsb.fi` fallback on HTTP 429), `AdsbDbProvider`, `CompositeLiveRadarService`, plus `BaseCommercialHistoryProvider` stubs for VariFlight / AeroDataBox / FR24
- `backend/services/analytics.py` — Flight pattern engine, route widebody comparison, registration analytics
- `backend/services/collector.py` — Async watchlist probe + free regional hub radar sweep (`run_regional_radar_sweep`) with SQLite route caching and 30-day rolling cleanup
- `backend/services/importer.py` — Heuristic CSV / free-text parser for FR24 / Flightera / VariFlight / Umetrip pasted history
- `backend/services/ai_agent.py` — DeepSeek, Qwen (OpenAI-compatible), and Google Gemini (native REST + multimodal screenshot parsing) with automatic fallback & local DB grounding
- `backend/routers/*.py` — REST API endpoints grouped by domain (`flights`, `routes`, `aircraft`, `watchlist`, `importer`, `ai`, `settings`)
- `frontend/` — `index.html`, `css/styles.css`, `vendor/echarts.min.js`, `js/{api,ui,charts,app}.js`
- `collect_once.py` — Standalone CLI collector for Windows Task Scheduler
- `cloud_collect.py` & `.github/workflows/cloud_collect.yml` — 0-cost 24/7 GitHub Actions collector storing Beijing-time daily JSON snapshots in `cloud_data/flights/YYYY-MM-DD.json` (30-day rolling prune, depends only on `httpx`)
- `backend/services/cloud_sync.py` & `sync_cloud.bat` — Pulls `cloud_data/` from GitHub and merges 30-day cloud snapshots into local SQLite
- `tests/test_core.py` — Automated pytest verification suite

## Commands (Windows)

```powershell
# Run automated tests
.\.venv\Scripts\python.exe -m pytest -q

# Start local dev server
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Run one-shot live radar collector
.\.venv\Scripts\python.exe collect_once.py manual_cli
```

## Notes for Future Feature Extensions

- **Adding Paid Aviation History Providers**: Implement subclasses of `BaseCommercialHistoryProvider` in `backend/services/providers.py` (`VariFlightStubProvider`, `AeroDataBoxStubProvider`, `Fr24StubProvider`), persist fetched rows via `upsert_flight_record()` so past dates are cached permanently in SQLite.
- **Windows PowerShell Gotcha**: The user's Windows environment restricts `.ps1` execution policies; always prefer `.venv\Scripts\python.exe` and `.bat` scripts for user-facing commands.
