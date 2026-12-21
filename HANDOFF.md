# HANDOFF.md — Antigravity ↔ Codex Shared Status Board

> **Living handoff doc (zero secrets).** Both Antigravity and Codex should read this at the start of a session and update it when shipping milestones or discovering new gotchas. Never paste raw API keys, JWTs, or passwords here.

## Live Infrastructure Snapshot

| Component | Endpoint / Identifier | Notes |
| --- | --- | --- |
| GitHub Repo | https://github.com/crt2050618/Carol-Rail-Trans | Branch `main` |
| Mobile / Online Edition | https://crt2050618.github.io/Carol-Rail-Trans/ | GitHub Pages, auto-built from `pages_src/` + `cloud_data/` |
| Desktop Local Backend | http://127.0.0.1:8000 | Served by Windows task `AeroPattern_WebServer` (`run_server_silent.py`) |
| Cloud Auth & AI Proxy | https://aeropattern-auth.cloud-auth-worker.workers.dev | Cloudflare Worker `aeropattern-auth` (`cloud_auth_worker/`) |
| Cloudflare D1 Database | `aeropattern-auth-db` (`f52c45ac-ceea-4e91-9dbc-71c609377680`) | Tables: `users`, `user_vault` (AES-256-GCM encrypted API keys) |
| Worker Secrets | `JWT_SECRET`, `VAULT_SECRET` | Stored in Cloudflare Secrets only (never in Git) |
| 24/7 Cloud Collector | `.github/workflows/cloud_collect.yml` | Runs `cloud_collect.py` every 10 min (`*/10 * * * *`), pushes `cloud_data/` |
| PC Scheduled Tasks | `AeroPattern_WebServer` (logon) & `AeroPattern_AutoCollect` (hourly) | Managed by `install_web_autostart.bat` / `stop_web_server.bat` / `install_auto_collect.bat` |

## Completed Milestones

- [x] **Cloudflare Auth Worker + D1 Deployed** (`e91af72`)
  - Deployed `aeropattern-auth`, initialized `users` & `user_vault` in D1, uploaded random 32-byte `JWT_SECRET`/`VAULT_SECRET`.
  - Fixed 5 `httpx` `r.ok` → `r.is_success` bugs in `backend/services/auth_service.py`.
  - Wired live Worker URL into `cloud_data/auth_config.json`.
- [x] **4-Source China Flight Capture + 10-Min Cron + China-First Ranking** (`baa4586`)
  - `adsb.lol` 4-batch global China fleet-type sweep (`/v2/type/A,B,C`) with `Retry-After` backoff.
  - Upgraded `adsb.fi` to official **v3** point endpoint across an expanded **20-point China grid**.
  - Added `Tar1090AircraftIndex` (`tar1090-db/csv/aircraft.csv.gz`, ~599k aircraft) to recover registration/type before `UNKNOWN` filtering.
  - Added best-effort `OpenSkyChinaProvider` and `AirplanesLiveProvider` (instant circuit-breaker on 403/429).
  - Raised GitHub Actions schedule from `*/15` → `*/10` min and `max_route_lookups` from 80 → 120.
  - Updated `backend/services/analytics.py` and `pages_src/js/pages_app.js` popular rankings to **China-first** (domestic CN↔CN → CN↔intl → overseas).
  - Confirmed 24/7 overnight capture while PC was powered off (15,340 real records on GitHub Pages by 2026-12-21 10:45 BJT).
- [x] **Gemini 3.5 Flash Upgrade + Cross-Device AI Verification + Windows Autostart** (`a450b94`)
  - Upgraded deprecated `gemini-2.5-flash` (HTTP 404 for new AI Studio keys) to `gemini-3.5-flash` across 7 files, updated Cloudflare D1 vault, and redeployed Worker (Version ID `f5385ef0-109b-4c44-8615-9be863d4d114`).
  - Verified both **DeepSeek** (`deepseek-chat`) and **Gemini** (`gemini-3.5-flash`) pass PC direct AND Cloudflare `/api/ai/proxy` under cloud account `crt2050618`.
  - Hardened `run_server_silent.py` (`os.chdir` + `sys.path`), added `install_web_autostart.bat`, and enabled Windows logon task `AeroPattern_WebServer`.
  - Losslessly resolved an earlier `cloud_data/flights/2026-12-21.json` rebase conflict (`2a4ee67`, merged 6,089 flights, 96.9% routed, 2,558 China-related).

## Verified Baseline

- **Unit tests**: `.\.venv\Scripts\python.exe -m pytest -q` → **`9 passed, 1 warning`**
  - Note: `test_account_auth_rules_and_uniqueness` is monkeypatched to isolate from the live Cloudflare Worker and local `data/settings.json`.
- **Cloud AI Vault (`crt2050618`)**:
  - `deepseek`: configured (`deepseek-chat`, masked `sk-d********c4b8`) — PC direct `OK` (~2.6s), Worker proxy `OK` (~0.65s).
  - `gemini`: configured (`gemini-3.5-flash`, masked `AQ.A********gOuw`) — PC direct `OK` (~3.0s), Worker proxy `OK` (~1.29s, zero fallback).
  - `qwen`: **not yet configured** (`has_key: false`).
  - Confirmed: background collectors, autostart server, and browsing make **0 LLM API calls**; keys are only billed on explicit user actions.
- **Mobile build**: `.\.venv\Scripts\python.exe build_pages.py` succeeds cleanly (output `site/` is git-ignored).

## Known Gotchas & Active Friction Points

1. **`cloud_data/` Rebase Conflicts During Bidirectional Sync**: Because GitHub Actions pushes every 10 minutes, `backend/services/cloud_sync.py`'s `git pull --rebase` can hit a conflict on `cloud_data/flights/YYYY-MM-DD.json` or `cloud_data/latest_status.json` and leave the repo in a detached `rebase-merge` state (this happened once on 2026-12-21).
2. **Free ADS-B China Coverage Ceiling**: `airplanes.live` returns HTTP 403 and `opensky-network.org` times out on the local China network (handled gracefully via fast fail/circuit-breaker; GitHub Actions US runners may still collect extra hits). Free sources remain limited by sparse volunteer ground stations inside mainland China.
3. **PowerShell `.ps1` Policy**: Always invoke `.\.venv\Scripts\python.exe`, `npm.cmd`, `npx.cmd`, or `.bat` scripts — never bare `npm` / `npx`.
4. **Local Autostart Server Has No `--reload`**: After editing backend Python files, restart `AeroPattern_WebServer` to serve changes on `http://127.0.0.1:8000`.
5. **Cloudflare MCP Plugin Scopes**: On this machine the Cloudflare MCP plugin lacked Workers/D1 write scopes, so Worker deployments use `npx.cmd --yes wrangler deploy` inside `cloud_auth_worker/`.

## Open Backlog (Suggested Antigravity ↔ Codex Split)

- [ ] **Harden `cloud_sync.py` auto-merge on rebase conflict** *(high value, backend-isolated)*: Catch `git pull --rebase` conflicts on `cloud_data/flights/*.json` and `cloud_data/latest_status.json`, merge both JSON sides losslessly by `(flight_no, origin)`, finish rebase automatically (or abort safely with a clear UI error — never leave the repo stuck in detached `HEAD`). Add pytest coverage using a temp git repo.
- [ ] **Verify/test 通义千问 (Qwen) API Key** *(waiting on user)*: Once the user saves an Alibaba Bailian key in Settings, verify PC direct + Cloudflare proxy + D1 sync.
- [ ] **Optional: Sync `model` overrides on mobile Pages UI**: Let `pages_src/js/pages_app.js` display the active provider/model from `state.cloudVault` (including `gemini-3.5-flash` and fallback status) and add a one-tap model selector / connection test button inside the mobile account modal.
- [ ] **Optional: Track `source_counts` & `china_flights_today` in desktop & mobile Cloud Overview UI** so the user can visually monitor daily China capture growth over the next 7–30 days.
- [ ] **Optional: Commercial Aviation History Provider**: Implement `VariFlightStubProvider` / `AeroDataBoxStubProvider` / `Fr24StubProvider` in `backend/services/providers.py` if the user later obtains a paid API key for 100% domestic schedule coverage & historical backfill.
- [ ] **Optional: Git commit/push guard for `AeroPattern_WebServer` & `build_pages.py`** and expanding `tests/test_core.py` for `cloud_sync.py` lossless merge logic.

## Handoff Checklist (Before Ending Any Agent Session)

1. Run `.\.venv\Scripts\python.exe -m pytest -q` (all tests green).
2. Check `git status -sb` (ensure no `data/`, `.env`, `site/`, `.wrangler/`, or leftover rebase state).
3. If backend files changed, restart `AeroPattern_WebServer` and confirm `http://127.0.0.1:8000` serves HTTP 200.
4. Update `HANDOFF.md` with new commit hash, verified baseline, and any new gotchas.
5. Run `git pull --rebase origin main` (losslessly merging `cloud_data/` if needed) and `git push origin main`.
