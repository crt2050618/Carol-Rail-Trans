# AGENTS.md — AI Collaboration Guide (Antigravity / Codex)

This repository implements **AeroPattern (航班执飞规律雷达)**, a local-first + 0-cost cloud web application for aviation enthusiasts (飞友) and passengers to inspect historical aircraft types per flight number, compare widebody rates across routes, track registrations & special liveries, auto-collect free live ADS-B data 24/7, share encrypted API keys across PC and phone, and run multi-model AI analysis.

## Architecture Principles (Keep These Intact)

1. **Zero-Build Frontend**: FastAPI serves `frontend/index.html` and static assets (`/static/*`) directly. `build_pages.py` packages `pages_src/` into `site/` using **pure Python stdlib**. Do **not** introduce a mandatory Node/Webpack/Vite build step unless explicitly requested by the user. Local ECharts is vendored at `frontend/vendor/echarts.min.js`.
2. **Dual-Theme Support**: `frontend/css/styles.css` defines `[data-theme="dark"]` and `[data-theme="light"]`. Every new UI component and ECharts chart must read theme CSS variables / `AeroCharts.themeTokens()` so dark/light toggling always looks clean.
3. **Deterministic Analytics First, LLM Second**: All percentages, widebody rates, day-of-week heatmaps, swap rates, streaks, and change-point alerts are computed deterministically in `backend/services/analytics.py`. Never rely on an LLM to count raw flight rows.
4. **Honest Data Provenance**: Every row in `flight_records` carries a `source` (`demo`, `opensky`, `adsb_lol`, `adsb_fi`, `airplanes_live`, `manual_import`, `ai_vision_import`, `aerodatabox`, `fr24`, `variflight`). `SOURCE_PRIORITY` in `backend/database.py` ensures real data overrides `demo` and `demo` never overwrites real data.
5. **Local-Only / Encrypted Secrets**: Local API keys are stored only in `data/settings.json` (git-ignored) or `.env` (git-ignored). Cross-device shared API keys are **AES-256-GCM encrypted** inside Cloudflare D1 (`cloud_auth_worker/`), with `JWT_SECRET` and `VAULT_SECRET` stored exclusively in Cloudflare Wrangler Secrets. Never hardcode, print, or commit credentials.
6. **Zero-Idle-RAM Scheduled Collection**: `collect_once.py` is a short-lived CLI job invoked hourly by Windows Task Scheduler (`AeroPattern_AutoCollect` via `install_auto_collect.bat`), exiting immediately after writing hits to SQLite. The local web server runs separately via `AeroPattern_WebServer` (`run_server_silent.py` via `install_web_autostart.bat`).

## Repository Layout

- `backend/main.py` — FastAPI app entrypoint & static frontend mounting
- `backend/config.py` — Local settings loader/saver with secret masking (default Gemini model: `gemini-3.5-flash`)
- `backend/database.py` — SQLite schema (`flight_records`, `aircraft_fleet`, `watchlist`, `collection_logs`, `ai_reports`, `callsign_route_cache`, `local_users`), `SOURCE_PRIORITY`, upsert helpers, and rolling `prune_old_records(retention_days=30)` cleanup
- `backend/aviation_ref.py` — Airline IATA/ICAO codes, aircraft normalization & widebody classification, global/major airport metadata
- `backend/seed_data.py` — Special livery reference fleet (`aircraft_fleet`), default watchlist, plus optional demo generator (disabled by default so the app runs on 100% real data)
- `backend/services/providers.py` — 4-source free live ADS-B & metadata:
  - `AdsbLolProvider`: 4-batch global China fleet-type sweep (`/v2/type/A,B,C`) with `Retry-After` backoff + `opendata.adsb.fi` **v3** point sweep (`lookup_by_point_fi_only`)
  - `OpenSkyChinaProvider`: best-effort China bounding-box feed (fails fast on timeout/HTTP error)
  - `AirplanesLiveProvider`: best-effort 8 China hub feed with instant circuit-breaker on HTTP 403/429
  - `VrsBulkRouteIndex`: 630k+ `vrs-standing-data.adsb.lol/routes.csv` callsign→route resolver
  - `Tar1090AircraftIndex`: 600k+ `tar1090-db/csv/aircraft.csv.gz` ICAO24→(registration, aircraft_icao) enricher
  - `AdsbDbProvider`, `CompositeLiveRadarService`, plus `BaseCommercialHistoryProvider` stubs for VariFlight / AeroDataBox / FR24
- `backend/services/analytics.py` — Flight pattern engine, route widebody comparison, registration analytics, **China-first** popular flight & route ranking
- `backend/services/collector.py` — Async watchlist probe + 4-source China full-fleet & 20-point grid radar sweep (`run_regional_radar_sweep`) with `tar1090-db` enrichment, SQLite route caching, and 30-day rolling cleanup
- `backend/services/importer.py` — Heuristic CSV / free-text parser for FR24 / Flightera / VariFlight / Umetrip pasted history
- `backend/services/ai_agent.py` — DeepSeek, Qwen (OpenAI-compatible), and Google Gemini (`gemini-3.5-flash` native REST + multimodal screenshot parsing) with automatic fallback & local DB grounding
- `backend/services/auth_service.py` — Cloud auth client (Cloudflare Worker + D1) with local SQLite fallback; uses `httpx.Response.is_success` (not `.ok`)
- `backend/services/cloud_sync.py` & `sync_cloud.bat` — Two-way sync between local SQLite and GitHub `cloud_data/flights/*.json`
- `backend/routers/*.py` — REST API endpoints grouped by domain (`ai`, `aircraft`, `auth`, `flights`, `importer`, `routes`, `settings`, `watchlist`)
- `frontend/` — Desktop zero-build web app (`index.html`, `css/styles.css`, `vendor/echarts.min.js`, `js/{api,ui,charts,app}.js`)
- `pages_src/` & `build_pages.py` — 0-cost mobile/online GitHub Pages edition (`site/` output is git-ignored; built by GitHub Actions)
- `cloud_auth_worker/` — Cloudflare Workers + D1 (`src/index.js`, `schema.sql`, `wrangler.toml`, `deploy_worker.bat`, `README_DEPLOY.md`) for cross-device auth, AES-256-GCM shared API key vault, and mobile CORS-free AI proxy
- `cloud_data/auth_config.json` — Connects PC backend and GitHub Pages frontend to the deployed Cloudflare Worker URL
- `cloud_collect.py` & `.github/workflows/cloud_collect.yml` — 0-cost 24/7 GitHub Actions collector running **every 10 minutes** (`*/10 * * * *`), storing Beijing-time daily JSON snapshots in `cloud_data/flights/YYYY-MM-DD.json` (**depends only on `httpx` + stdlib**)
- `collect_once.py` — Standalone hourly CLI collector for Windows Task Scheduler (`install_auto_collect.bat` / `uninstall_auto_collect.bat`)
- `run_server_silent.py`, `install_web_autostart.bat`, `stop_web_server.bat` — Silent Windows logon autostart (`AeroPattern_WebServer`) serving `http://127.0.0.1:8000` (logs to `data/server.log`)
- `tests/test_core.py` — Automated pytest verification suite

## Commands (Windows)

```powershell
# Run automated tests
.\.venv\Scripts\python.exe -m pytest -q

# Start local dev server (hot-reload)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Run one-shot local radar collector
.\.venv\Scripts\python.exe collect_once.py manual_cli

# Run cloud collector locally (4-source China full-fleet + 20-pt grid)
.\.venv\Scripts\python.exe cloud_collect.py

# Build mobile GitHub Pages static bundle into site/ (not committed)
.\.venv\Scripts\python.exe build_pages.py

# Deploy Cloudflare Auth Worker (use npx.cmd on Windows PowerShell)
Set-Location cloud_auth_worker; npx.cmd --yes wrangler deploy
```

## Co-Development Protocol (Antigravity ↔ Codex)

1. **Read `HANDOFF.md` First**: Check live URLs, verified baseline, active gotchas, and open backlog before starting work; update `HANDOFF.md` after shipping major milestones.
2. **Respect `cloud_data/` Push Races**: GitHub Actions pushes fresh snapshots to `main` every 10 minutes. Always run `git pull --rebase origin main` before pushing. If `cloud_data/flights/YYYY-MM-DD.json` conflicts during rebase, **merge both JSON sides losslessly by `(flight_no, origin)`** and recompute `cloud_data/latest_status.json` — never blindly discard either side.
3. **Never Commit Runtime / Secret Files**: Keep `data/`, `.env`, `site/`, and `.wrangler/` out of Git. Never print raw API keys or JWT tokens in logs, docs, or commits.
4. **Dependency Discipline**:
   - `cloud_collect.py` must depend **only** on `httpx` + Python stdlib (fast CI install).
   - `build_pages.py` must stay **pure Python stdlib**.
   - Frontend (`frontend/` and `pages_src/`) stays **zero-build**.
5. **Windows & API Gotchas**:
   - PowerShell execution policy blocks `.ps1` wrappers (`npm`/`npx`): always use `.\.venv\Scripts\python.exe`, `npm.cmd`, `npx.cmd`, and `.bat` scripts.
   - `httpx.Response` uses `.is_success` (NOT `.ok`).
   - Google AI Studio deprecated `gemini-2.5-flash` for new users (HTTP 404); default to **`gemini-3.5-flash`**.
6. **Restarting the Local Autostart Server**: `AeroPattern_WebServer` runs `run_server_silent.py` **without `--reload`**. After editing backend code, restart the scheduled task (`Stop-ScheduledTask -TaskName 'AeroPattern_WebServer'`, kill port 8000 listener if still alive, `Start-ScheduledTask -TaskName 'AeroPattern_WebServer'`) before verifying `http://127.0.0.1:8000`.
7. **Adding Paid Aviation History Providers**: Implement subclasses of `BaseCommercialHistoryProvider` in `backend/services/providers.py` (`VariFlightStubProvider`, `AeroDataBoxStubProvider`, `Fr24StubProvider`) and persist fetched rows via `upsert_flight_record()` so past dates are cached permanently in SQLite.
