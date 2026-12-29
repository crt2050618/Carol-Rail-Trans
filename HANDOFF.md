# HANDOFF.md — Antigravity ↔ Codex Shared Status Board

> **Living handoff doc (zero secrets).** Both Antigravity and Codex should read this at the start of a session and update it when shipping milestones or discovering new gotchas. Never paste raw API keys, JWTs, or passwords here.

## 2026-12-29 — CTU end-of-board recovery

- The Dec 28 arrival board had 103 pages. A gateway failure on A103 deferred the page and led to the empty A104, whose forward-arrow link points to another nonexistent page. Require explicit numbered links, the correct yesterday/direction marker and an empty board immediately past the final numbered page to stop. Retain and retry failed pages. Mismatched active pages, missing date markers and unnumbered empty responses still fail closed.
- Verified against public CTU arrivals pages 1, 102, 103 and 104, plus an offline 502 → empty → retry test. 178 Python and 28 Node tests and the standard-library build passed. The desktop server restarted on the sync fix and returned HTTP 200.

## 2026-12-29 — Desktop catch-up on slow links

- The user resumed the western, regional and global work. The 10-minute cloud jobs were succeeding while desktop fetches timed out on a multi-hour backlog. The snapshot client's fetch and clone can now take up to six minutes with a 50-second low-speed guard. Other commands keep the 60-second limit. No change to the two-way merge or scheduler.
- The actual 23:36 BJT AutoSync run succeeded with 17,789 inserts, 1,516 updates and zero outbound changes. 176 Python and 28 Node tests and the stdlib Pages build passed. Investigating CTU source health separately.

## 2026-12-29 — Registration consistency at the pause

- The 5f4c7db publication was verified against the live site and the desktop DB. All 1,267 checked records including 385 additions matched. All 8,013 archive observations matched by flight, date, route, type and tail, including six promoted to airline evidence. 239,469 pre-work SQLite IDs were retained. The two clients had identical sets of 213,647 unique typed complete segments for 20–28 Dec. Twenty older observations used unhyphenated B registrations in the public file. The Pages build now formats them with the existing SQLite normalizer in both the daily files and the legacy bundle, leaving the source snapshots byte-for-byte intact.
- The last additional sweep has stopped as requested. Of the dated airline results checked so far, 406 movements remained outside the typed view at this checkpoint. 402 had no model field, three had only a family label and one could not be safely reconciled with the existing unassigned tail. This is separate from the 152 pending lookup candidates below. Do not infer a missing registration. For example, B-32TN currently has no matching thumbnail in either public photo API. The JetPhotos link remains available.
- 175 Python and 28 Node tests and the standard-library build passed. On the public mobile viewport and local desktop, the two 3U8229 segments showed the expected separate endpoints. TV9996, CZ6951 and 3U6139 all had matching registration photos.

## 2026-12-29 — Paused at the western airline checkpoint

- The user requested a stop after this stage. Do not resume the one-off backfill until asked. Existing production jobs, including airline queries, daily archives, site deployment and Windows synchronization, remain enabled. No new service, subscription or secret.
- Relative to 4d83fd5 for 20–28 Dec BJT, 385 more dated domestic legs carry verified aircraft types (3U 171, CZ 135, TV 79), including 172 western legs. All have both actual times. 368 also have registrations. The other 17 have an exact airline model only. All 236,267 earlier raw records remain in place or in prior observations. No visible domestic key was lost. The isolated import preserved every one of 253,445 SQLite IDs, passed integrity_check, made no changes the second time and matched all 1,267 cross-checked entries in both outputs. The 8,013 archive keys retained their aircraft, with six promoted to airline evidence.
- Against 8c94d76 for these same nine dates, including intervening cloud sweeps, typed domestic observations increased from 57,288 to 58,970 (2,878 to 3,184 directed airport pairs). WEST on both ends went from 2,260 to 2,930 (278 to 354 pairs). Regional equipment went from 1,400 to 1,777. The 32 targeted misses remain resolved by date, number, both endpoints and registration. These overlapping subsets measure recorded volume, not timetable completeness.
- Local-only recovery files in data/vrs_cache/legs1228/recovery29/ include 280 sanitized responses (97 SC, 103 CZ and 80 TV), interruption.json and extra.py. The temporary process is stopped. Rebuild the lead list against the latest snapshots on a future user request, retaining cached replies and excluding completed legs. 152 dated lookups were still candidates at the checkpoint, including retries, not 152 confirmed flights. The additional observations without enough evidence for an aircraft assignment remain outside statistics. Inspect data/reports/awaiting_aircraft_20261220-28.csv before seeking independent evidence. Never propagate a tail through a stop or relax the in-flight timing margin.
- Local reports in data/reports/ include west32.csv, domestic_recovery_20261220-28.csv, domestic_pairs_20261220-28.csv, domestic_extra.csv and archive_added.csv. Re-run the normal checks after every rebase. No runtime files belong in source control.

## 2026-12-29 — Airframe reference discrepancies

- B-30D8 / 781866 appears as A20N in the downloaded index but the airline identifies the A321 family. The airframe is an A321-271N (A21N) per https://www.planespotters.net/airframe/airbus-a321neo-b-30d8-sichuan-airlines/rmdl1g and https://www.flightradar24.com/data/aircraft/b-30d8. B-329Y / 781DB9 is an A319-153N (A19N) per https://www.flightradar24.com/data/aircraft/b-329y. Some earlier radar rows showed A319.
- Correct only the exact registration, ICAO24 and conflicting code together. Preserve prior snapshot values, the SQLite ID and its history. A type correction cannot independently resolve a pending segment. Dec 24 CZ3464 has two separate airline-confirmed movements. Only the later CKG–CAN leg matches B-329Y in flight, so LXA–CKG has a confirmed type and no assigned tail.
- 174 Python tests, 28 Node tests and the standard-library build passed.

## 2026-12-29 — Western history queue and full archive verification

- Archive 5cf4996 vs 91de549 for 28 Dec BJT. All 27,930 prior rows survived, including superseded values. 7,943 net rows and 70 previously unresolved legs made 8,013 additional typed segments available. Mainland +304 (22 within WEST, 11 on regional models), other regions +7,709 (30 regional model codes across 3,980 directed airport pairs). These are observed legs. No guarantee of passenger service, ticket number or landing. Replaying the archive made no change. The public daily files and local SQLite matched all 8,013 by date, normalized number, endpoints, model, registration and source, with no missing original IDs. 213,260 typed complete keys for 20–28 Dec matched across both clients at this checkpoint.
- Historical flight and registration views on the live site at 390 CSS pixels and local desktop at 1366 both loaded exact-tail photos for G54337 CKG–INC B-657V (C909), GR501 ACI–SOU G-NETS (DHC6), OG125 BHE–CHC ZK-JSK (JS32) and GBA101 AKL–GBZ ZK-SDD (C208). Use 28 Dec in the calendar. Confirmed reference thumbnails, not photos of the flight itself.
- Share up to half the 36 historical airport-pair slots with dated observations of unverified western stops on days 2–7. Rotate the retained airport searches and keep yesterday's queue, including radar-dark routes. Tibet uses remaining capacity after days 1–3. No increase to the existing daily limits (3U 288, CZ 144, TV 144) or per-sweep limits. This takes effect on the next daily queue rebuild. It does not rewind current jobs. A replay from 5cf4996 against 302 additional airline-confirmed segments raised the number reachable in that queue from 41 to 89, including 36 additional western pairs counted by day and flight. This is a replay on a selected sample.
- The public TV6083 lookup for 28 Dec returned FlightStatus.Error with code -2 and the English no-flight message instead of FlightStatusResult. Handle only this exact combination as empty. Leave other failures, rate limits and retries intact. The original request had advanced after two KeyErrors and the collector will retry on its normal schedule.
- 172 Python and 28 Node tests passed. The standard-library Pages build succeeded.

## 2026-12-29 — Archived regional and stopover observations

- Reuse the existing ADSB.lol daily archive download for mainland multi-stop flights and overseas regional equipment. Archive v4 requires a matching registration and type in the aircraft index, direct named ADS-B fixes with adequate position quality, 60–180 seconds between fixes, plausible displacement, direction and speed. A fix fitting any nonconsecutive airport pair is ambiguous. Require separate observations and enough connection time for a second leg. No tail or fix propagates across a stop. These matches use observed status. No new service or credential.
- The existing strict low climb/descent path remains intact. Review the most recent completed v3 day once without reclassifying existing segments. Retain competing aircraft in private archive caches so a repeat rejects the same conflicts. Leave pending and prior values intact when an assignment cannot be verified. SF50 no longer aliases the Fokker F50.
- A 48 MiB public archive sample for 28 Dec UTC contained 1,044 complete aircraft traces. The baseline pass returned the same 158 hits. For 28 Dec BJT, 116 new overseas commuter legs and 4 mainland segments passed, including separate HO1108 observations on LHW–LNL and LNL–PVG. A second application changed nothing and all 27,929 prior records compared equal. Do not extrapolate to the complete archive. The public site has also been checked for the 33 revised source labels and all 2,516 live pilot records.
- All 167 Python and 28 Node tests and a stdlib-only Pages build passed.

## 2026-12-29 — Daily public snapshots and overseas photo checks

- The 63a349b live pilot was verified by flight, directed segment, type and registration for all 2,516 rows on the public site and PC. The parallel sweep replaced the source on 33 matching airframes with adsb.fi without changing the fields above. Include all four radar sources when status is observed. 42c5d45 ran the new matching step in GitHub and added 84 more legs (14 regional) using three type requests. These are actual counts, not a daily forecast.
- Confirmed exact-tail thumbnails on the public mobile viewport and the local desktop for ZK-SDD, ZK-SDB, ZK-ECJ, VH-ZRN, VH-FKF and JA01JC. GBA110 links now work on local FastAPI too. These are reference photos by registration, not dated proof of a particular flight. The original desktop test had been landing on its default flight.
- Modern web clients validate raw daily bytes, pack at most two days concurrently and reuse unchanged days. Cache only public, hash-keyed parts, commit the index after all data arrives, retain v1 offline migration and a full-bundle fallback. Preserve the version-one files for installed apps. Full-inventory prefix suggestions replace first-600 truncation. Profiled the same 243,391 records at 390 and 1366 CSS pixels in isolated Chrome. After garbage collection, the initial query used 15.1 MiB JS heap plus 6.9 MiB backing storage vs 62.4 + 1.1 before. This measurement excludes native UI and network memory. Verified flight, route, registration, theme change, offline recovery, source-only changes, invalid hashes and blocked cache writes.
- 163 Python and 28 Node tests passed, plus the stdlib-only Pages build. All 2,516 pilot records now carry the correct airborne evidence in the generated daily file.

## 2026-12-29 — International airborne coverage and commuter aircraft

- Three live sweeps around 12:17, 12:35 and 12:44 BJT added 2,516 distinct overseas keys to ad93d74 for 29 Dec, including 447 regional legs across 21 equipment codes. They cover 2,068 directed airport pairs, of which 1,901 were new for the day. Airports on the added legs carry 117 distinct country or territory codes in the reference table. All 13,080 previous rows compare equal by key. The original cloud run timestamp is unchanged. Examples include GBA110 ZK-SDD, OG364 ZK-ECJ and ZL4377 VH-ZRN. Treat these as observations and directed pairs, never a percentage of worldwide schedules.
- global_feed.py uses only the already-downloaded public ADSB.lol data, VRS airport coordinates and callsign itineraries, with tar1090 cross-checks. It appends after mainland recovery. Require a recent airborne position, direction, a two-airport itinerary and a unique identity. Skip overnight continuations, conflicting IDs, suspect commuter assignments, known freighters, existing records and mainland routes. Never turn an observation into a confirmed arrival. Use BJT for partitioning. Both clients flag this evidence. Do not map GBA to GF or report operating identifiers as ticket numbers.
- Cloud mode combines the 100 type codes in three paced batches, matches the watchlist in memory across the existing feeds and honors Retry-After. A nominal 144 sweeps use 432 type requests per day. No extra per-flight lookup for the new global matching step. Feed availability and rate limits still apply. Check global_feed, adsb_lol_requests and adsb_lol_retry_at in latest_status.json. Rebase recomputes the daily subset totals. Sources include https://www.adsb.lol/docs/open-data/api and https://github.com/adsblol/vrs-standing-data. See also https://www.aspm.faa.gov/aspmhelp/index/ASQP__Carrier_Codes_and_Names.html for operating carrier codes.
- 162 Python and 24 Node tests passed, plus a stdlib-only Pages build. All 2,516 new keys, models, registrations and source markers matched in the resulting daily part.

## 2026-12-29 — First domestic publication for 20–28 Dec

- Against 8e7c370, distinct typed mainland segments rose from 57,458 to 58,268 (+810). Those with both endpoints in WEST rose from 2,288 to 2,730 (+442). Regional equipment rose from 1,411 to 1,766 (+355, E190, E195 and C909). These subsets overlap. No existing mainland key disappeared. Against the original 8c94d76, including intervening live and archive sweeps, the increases were 980, 470 and 366 respectively. Count by date, normalized operating number and directed airport pair. These are observed volumes.
- The 38-way targeted western check previously matched 6 legs by date, number, both airports and registration. All 38 now match. Of the last 32, six have the aircraft directly from Sichuan Airlines, 16 combine a timed airline movement with a dated independent registration and ten use independently verified historical records. The daily files link the individual historical checks. Of the 810 added keys, 778 are outside this sample. Keep externally verified history distinct from scheduled data collection.
- Reconciled four previously unassigned CGZ/GY spelling pairs in the archive with identical aircraft. Original rows remain as prior observations. Regression tests cover the two pending observations that kept changing the same local record on a second import. All 227,727 previous raw observations were preserved in place or as prior values, including obsolete labels. The SQLite trial kept all 240,410 original IDs, passed integrity_check, matched all 873 selected observations in the Pages bundle and made zero changes on repeat import. The new archive recovered 129 domestic records for 28 Dec relative to its input. 135 Python and 24 Node tests passed.

## 2026-12-29 — Timed observations across stops

- Preserve discrete CSN/TBA radar fixes in daily snapshots through live collection, buffer replay, rebase and archive recovery. Merge only matching callsign, registration, transponder, model and day. A sighting before takeoff and a sighting after landing cannot establish the aircraft between them. A trial using earlier snapshots of the same days matched 10 more Southern registrations, including nine movements that otherwise lacked a usable model.
- Archive version 3 also considers real sparse position fixes bracketed within 90 seconds by identical callsigns on one aircraft. Still require a low climb and descent at consecutive airports. Absent names, a different callsign, ground breaks and long gaps cannot supply those brackets. The archive retains actual time samples separately for matching airline status.
- 134 Python tests, 24 Node tests and the standard-library build passed. The 12:05 BJT live sweep published at 12:08 and returned successful results from all six movement boards.

## 2026-12-29 — Western airline status and regional aircraft

- Run [52444196822](https://github.com/crt2050618/Carol-Rail-Trans/actions/runs/52444196822) produced ecf8eb8. The Sichuan, Southern and Tibet boards returned 10, 6 and 2 timed segments. They wrote 10, 1 and 1 respectively. Southern's 60402 means no flights. Its 32N records have inconsistent A321NEO labels. Require an independent aircraft match for those records. A confirmed registration can supersede a model-only observation from the same board with the earlier fields preserved.
- Registration results and the chosen flight day share a lazy, bounded photo lookup. Match the registration even in the photo link, retain photographer credit and offer the source search on misses. No image files go into the bundle or SQLite. A registration photo may have been taken on another date. Verified E190, E195 and CRJ-900 in Chromium at 390 and 1366 px and CRJ-900 on the local server. 130 Python and 24 Node tests passed, plus the pure standard-library build.

- The existing ten-minute sweep now queries public [Sichuan Airlines](https://global.sichuanair.com/online-services/flight-status), [China Southern](https://www.csair.com/cn/status/) and [Tibet Airlines](https://www.tibetairlines.com.cn/stdair/homepage) boards independently. At most two Sichuan, one Southern and one Tibet lookup per sweep after 02:00 BJT. Each board has its own timeout, retry and cursor. Airport pairs and numbers are leads only. Exclude cancellations, codeshares, summaries, mismatched dates, incomplete times and diversions. Xinjiang means CZ flights touching the region, not a claim as to the employing branch.
- Use the actual segment's registration with a unique tar1090 match, an exact full model designation, or a unique operating callsign and aircraft strictly inside the actual flight interval. No equipment transfer across stops. A cabin code alone never determines a model. Untyped movements stay out of analytics and are rechecked against delayed observations for seven days. The collector's working queues stay out of Pages. Dated individual history checks are separately attributed and never queried by the recurring job.
- One of the existing ten HNA-group lookups can verify regional flights anywhere in the mainland. The same four fleet queries now cover the additional regional jet and turboprop designators. [GY / CGZ](https://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TZTG/201512/t20151216_26202.html) maps to Colorful Guizhou. A database upgrade retains the original IDs and saves corrected labels in history. Overlapping GY and CGZ legs count once.
- Before release a trial against 0a252dc on 20–28 Dec retained 227,541 source rows directly or in prior observations. Importing that trial into a copy of SQLite retained 239,241 existing IDs, passed integrity_check and wrote nothing on a second pass. All 482 trial records agreed with Pages. Do not extrapolate from the targeted western sample or use schedules as actuals.
- All 128 Python tests and 23 Node tests passed. The standard-library Pages build succeeded. The independent historical recovery is published separately after the first live checks.

## 2026-12-29 — Western recovery, final comparison for 20–28 Dec

- Compared with 7f4228d before resuming, distinct mainland legs with both airports in WEST went from 1,913 to 2,232 (+319, +16.7%). Of these, 315 were historical recoveries and 4 were concurrent automated additions through 0475c0d. No western keys were withdrawn. The western subset touching Tibet grew from 208 to 246. The 9-day comparison counts date, normalized flight number and directed airport pair with identified type. This measures recorded volume, not the percentage of all scheduled or flown services.
- The second pass checked 85 flight/date combinations and found 120 confirmed legs. Of the 82 western legs in that targeted airline sample, 12 matched the original snapshot and 82 matched after recovery, including aircraft type and registration. Do not extrapolate from this selected sample. A separate correction split 8L9649 and 8L9650 on 27 Dec at Luzhou using four timed segments. The original endpoints are in prior_observations. No mainland endpoints were withdrawn in this pass except those two.
- Verified preservation of all 227,170 rows in the nine initial files. Trial import into a copy of SQLite retained 233,068 IDs, passed integrity_check, matched all 876 new-source rows for 27–28 Dec on Pages and was idempotent. The first cloud run on 5cd7a3d selected 162 leads across 8 carriers, checked ten numbers, wrote four segments and published the website. No paid API, extra cron or user import required.

## 2026-12-29 — Western flight recovery, first batch

- The ten-minute collector interleaves eligible carriers, prioritizes confirmed plateau services and keeps at most 216 recent leads plus the existing seed list. The last three days supply leads. One slot per run can recheck an existing file from two to seven days ago with no matching western airline confirmation. The remaining slots continue VRS discovery. Successful checkpoints avoid cycling through the same pool twice for yesterday. The existing midday and evening checks for today remain. Still ten airline queries per run at most, no new service, account or PC job.
- BJT 20–27 Dec, counting distinct service date, normalized flight number and directed airport pair with an identified type. Both endpoints must be mainland airports in movement_feed.WEST. Compared with 7f4228d, 1,610 became 1,857 (+247) including 178 → 216 touching Tibet. No previously visible domestic keys were lost in this batch. All 199,606 existing rows survived as current or prior observations. Newly confirmed records include Yushu → Xining and Qamdo → Chongqing.
- From pre-correction 4cf92a6, the western total rose from 1,673 to 1,857 (+534 new, 350 unconfirmed or corrected endpoints removed from direct counts). Directional pairs went from 191 to 234. The Tibet subset went from 84 to 216. Across mainland China, 59,041 became 50,757 after 9,027 unsupported or corrected direct keys were excluded and 743 added. An independent targeted sample of 38 previously missing western legs matched 6 after the changes by date, number, endpoints and registration. The sample is not a national coverage estimate.
- Validation used the saved dated airline results and 194 of 200 Shuangliu board pages captured on 28 Dec for 27 Dec. The six missing pages were not reconstructed. A copy of SQLite retained 213,544 IDs, passed integrity checking and agreed with Pages on all 991 rows with new provenance. Repeat import made no changes. All 105 pytest and 23 Node tests passed and the standard-library-only build succeeded.

## 2026-12-29 — App snapshot refresh

- Windows 1.0.1 displayed 226,585 rows at 23:45 BJT, matching Pages at inspection. A separate PC mirror fetch failed at 23:36 and recovered at 23:46. Two isolated full downloads took 35–40 seconds against the previous 45-second timeout. The reported stall on the user's device was not independently reproduced.
- Pages now exports a versioned health marker, data/index.json and a file per service day alongside the unchanged full bundle. Clients reuse a day only after checking its SHA-256 including row sources. Metadata and source offsets are rebuilt on each publication. Changed days include historical corrections. Failures fall back to a validated full download with a 120-second deadline, then the previous local cache. Visible clients retry and recheck on focus. No change to the installer, account data, collection cadence or hosting.
- Tested the 23:45 → 00:05 change from 226,585 to 227,501 rows against 5190141 and 5c4a50a. The result matched the full bundle including ratings and provenance. Local gzip totals for four changed dates plus metadata were 860,565 vs 2,091,849 bytes (58.9% less in this sample). Isolated Chromium tests at 1366 and 390 px retained the cached result on a corrupt daily and full response, then recovered via manual refresh and focus. 103 pytest and 23 Node tests passed. The isolated checks did not use an Android device.

## 2026-12-28 — P0 deployment and first historical pass

- Cloud Actions on commit 86ee0ea published verified airline data and airport rows in 7beeb43. The independent archive review in dd1ee47 yielded three two-ended traces. The public Pages bundle served the two legs of 8L9563 and the Yibin–Taizhou arrival GY7237. The three-day discovery queue now gives recent confirmed western flights priority, including numbers whose standing data no longer matches.
- For the first historical pass against 4cf92a6 (20–27 Dec BJT), 310 additional mainland flight/date/leg keys were confirmed, including 218 within western China. Of 9,027 former mainland keys no longer reported as direct segments, 8,960 were still pending in the raw files. Old rows that share an origin with a corrected observation are retained inside prior_observations. All pre-existing rows were checked. For 27 Dec, 70 distinct western segments outside the seed list were confirmed, including 68 absent from the baseline. The denominator is the matched airline sample only.
- After testing the review with a copy of the local database, a second sync made zero inserts and zero updates. All 427 new-source rows (309 airline, 115 corroborated CTU, 3 archive) present in both the Pages preview and SQLite. 102 Python and 20 Node tests passed.

## 2026-12-28 — P0 leg resolution and official movement collection

- The existing ten-minute GitHub Actions collector now runs three independent public reads via `movement_feed.py`. [Hainan Airlines](https://new.hnair.com/hainanair/ibe/common/flightDynamic.do) requires a dated arrived segment, actual departure and arrival, and a unique tar1090 registration-to-model match. A public label is required for an N-suffixed revision. [Chengdu Shuangliu](https://www.cdairport.com/dynamic3.aspx?t=8&inout=D&date=-1) needs an actual time, matching radar callsign, adjacent leg and time window. [Taizhou](https://www.tzairport.cn/home/view/departure?keys=&page=1) can report an aircraft type without a tail. No scheduled-only rows, paid APIs, new cloud storage or local background jobs.
- A sweep attempts up to ten airline numbers, two CTU pages and the two HYN boards. Source-specific timeouts, backoff, next offsets, failed pages and observed vs written counts are under latest_status.json → movement_feed. Discovery uses VRS and selected numbers. Only actual movements are written. Short rolling airport windows, unsupported carriers and flights without confirmed tails remain gaps.
- VRS now preserves the full itinerary. A multi-stop observation cannot fall through to a stale direct cache. Unassigned radar records have status route_pending. Raw endpoints stay in the daily files and SQLite. Pages and the flight_observations view suppress unproven endpoints, retain aircraft lookups and avoid counting a pending record alongside a resolved flight. Replacements preserve prior_observations in JSON and flight_record_history locally. Automatic export excludes pending rows.
- ADS-B archive v2 uses separate caches and rechecks the latest legacy day once. Require a time-ordered climb and descent close to adjacent airports, accounting for high field elevation. Unpublished UTC data does not advance coverage. The next regular run retries it.
- Pre-release checks passed on Windows with 100 pytest cases, 20 Node tests and the standard-library-only Pages build. A copy of the local database preserved all 213,544 IDs, passed integrity_check and wrote zero additional rows on a second sync. The 21 eligible cases in the earlier targeted sample of 104 gaps matched an independent date, number, endpoints and registration. This is a targeted check and does not estimate national coverage.

## 2026-12-28 — Mainland route coverage audit (read-only)

- For 20–26 Dec 2026 BJT, 51,102 mainland rows matched on flight number, date, endpoints, aircraft type and registration across Git snapshot `49092d6`, the 28 Dec 02:18 site export and local SQLite. The 27 Dec snapshot was still awaiting archive backfill and was checked separately. No runtime data or collector changes.
- Against the [WhatFliesWhere 26 Dec reference](https://whatflieswhere.com/data/routes) (CC BY-NC 4.0, personal noncommercial audit only), 1,743 of 3,073 mainland airport pairs had zero rows, 146 had only one direction and 1,184 had both. Reference gaps may include seasonal service. Targeted Flightera checks found 104 unmatched flown legs on 63 pairs. Of these, 60 had no same-day number or callsign (32 had no sign of that registration all day). The other 44 matched the endpoints of a multi-stop VRS sequence, 41 with the same registration and 3 with a different one. Checking normalized aliases and available adjacent days found no matching leg. Do not extrapolate these targeted samples to a national missed-flight rate.
- Recheck route resolution before expanding the radar grid. `VrsBulkRouteIndex` in `backend/services/providers.py` collapses airport sequences to their endpoints. 7,805 mainland rows matched the endpoints of multi-stop sequences. 825 empty pairs appear as adjacent legs in such sequences when including records with an external endpoint. Use those as leads only. The archive reuses this lookup, keeps only the first qualifying sighting per callsign in each trace and can skip a candidate when an unresolved entry has the same number. On 23 Dec TV9882 used B-8420 for SHA–CTU and B-320G for CTU–LXA. Require dated leg and aircraft evidence before assigning a registration or updating analytics. Keep unknown aircraft, static routes and operating permits out of real flight counts.

## 2026-12-27 — Windows 1.0.1 high DPI fix

- Fixed bitmap scaling on high density screens. The .NET Framework 4.8 app needs both the Windows compatibility manifest and AeroPattern.exe.config next to the EXE. Keep PerMonitorV2 and WebView2 native zoom. The standalone setup wizard embeds its own DPI manifest and can update an existing install.
- On a 3120×2080 screen at 200%, the old client reported 96 DPI, DPR 1 and 1184×781 WebView pixels. The new one reported 192 DPI, DPR 2 and 2374×1569 pixels (1187×785 CSS). Smoke tests now enforce DPI, DPR and width agreement. The installed copy was upgraded in place and the real window also reported 192 DPI and PerMonitorV2. Only one physical display tested.
- MSI extraction matched all six files. 75 Python and 20 Node tests passed, Pages bundle built, Cloudflare preview downloads hash-verified. Windows EXE and MSI are 1.0.1, Android stays on 1.0.0. Previous Windows direct links redirect to the original GitHub assets. No data migration needed.

## 2026-12-26 — Windows setup wizard and account lists

- v1.0.0 EXE embeds the published, unchanged MSI. Run apps/windows/installer.ps1 with PowerShell 7. The wizard offers per-user folder selection for new installs, desktop shortcut, launch and manual taskbar pin guidance. Existing installs keep their path. Embedded digest, installed-mode controls and preview downloads checked. No installation changes on the owner's PC.
- Android, Windows and online Pages now synchronize authenticated accounts via POST /api/library. Additive cloud_auth_worker/library.sql applied to D1, auth Worker deployed with existing bindings. Encrypted lists, optimistic updates, recent operation IDs for retries. Unchanged API vault, radar and flight snapshots. Local FastAPI admin remains separate.
- Legacy lists are kept on the original device. First login backs up guest lists locally, merges by flight number within 30 favorites / 25 searches. New searches and favorites go first. Keep the device storage until a successful sync. See apps/README.md.
- 75 Python and 20 Node tests passed. Three isolated Chrome profiles with the real Worker against in-memory SQLite passed login, migration, offline edits, deletion, reconnect and account switch. No Android hardware or fresh Windows installation tested.

## 2026-12-26 — AeroPattern v1.0.0 for Android and Windows 11 x64

- Cloudflare Pages project `aeropattern` serves the separate download site at https://aeropattern.pages.dev/ with both binaries and checksums. Public query UI stays at https://crt2050618.github.io/Carol-Rail-Trans/ for browsers, Android System WebView and Windows WebView2. Keep this URL stable. Preserve the local PC service for private database management, collection, imports and existing stored settings. Each browser/app profile has independent history and favorites.
- See apps/README.md for tools and release steps. Never replace the Android signing identity under ignored data/signing (DPAPI for this Windows user). Back up the key securely before changing Windows accounts or reinstalling. APK v2/v3 signature and alignment verified, no Android device test. MSI unsigned, admin-extracted files verified. An isolated x64 WebView2 smoke build loaded flight and favorite controls. Do not commit installers or upload data/ to either host.
- build_pages.py stages a new shell, keeps a previous output on validation failure, and provides data/preview.json from the same source. The app checks health each visible minute and on reconnect. Only public assets and the last valid flight bundle are cached. UI changes publish through the existing Pages workflow. Standalone landing page and installer releases are separate. No changes to collection or production databases.
- 75 pytest and 17 Node tests passed. Checked 170,497 snapshot identities with no differences and tested Chrome at 1366 and 390 px including offline reload, damaged snapshot, recovery, route comparison and favorites. Both installer digests verified on Cloudflare preview.

## 2026-12-25 — Flight favorites

- The local and Pages clients use the same bookmark control in the flight header and an expandable list above query history. Each browser origin keeps its own `aeropattern.flightFavorites.v1` list, independent of accounts, the 25-query history and the collection watchlist. No Worker or database changes.
- One entry per flight number, newest first. Opening an entry restores its saved airport pair without changing the order. Adding a 31st entry removes the earliest one and names it in the toast. Storage changes refresh same-origin tabs. If storage fails, changes remain in the open page only.
- Verified 71 Python tests and 14 Node tests, including tests/favorites.test.mjs. Chrome at 1366px and 390px verified both themes, save, removal, reload, original leg, separate history and automatic eviction.

## 2026-12-25 — Flight dashboard and segment-level accuracy

- Both editions use shared zero-build `frontend/js/flight-view.js` and `frontend/css/flight-view.css`. Keep the order of flight and airports, dated aircraft and registration photo, interactive weekly calendar, summary, then details. Missing days do not establish cancellations. Existing navigation, history, import, AI, and management controls remain available.
- Flight and AI requests accept origin and destination. Compare exact airport pairs even in same-city or bidirectional results. The default favors real, complete, most recently observed segments, then sample count. A source can still associate the same flight/registration with multiple segments on a date. These are observations, not confirmation that the inferred route was flown.
- `backend/services/analytics.py` owns score_leg and recommendation_score. Pages precomputes ratings for 7/14/30-day inclusive Beijing windows, keyed by flight|origin|destination and known sample count after daily deduplication. The tuple holds stability, grade and recommendation. For a new Pages window, extend the build window list too. Unknown aircraft do not dilute widebody rates. Fewer than 7 distinct known dates gives no rating or recommendation. 7–13 days are preliminary. Weekday evidence needs at least 14 days. Equal records are required for equal results, since local imports and sync lag can change samples.
- 71 pytest and 12 Node tests passed. Verified stdlib-only Pages build with python -S. Restarted AeroPattern_WebServer. Chrome desktop 1366px and Pages preview 390px passed dark/light, photo and date navigation, SHA–PEK navigation and B-8331 tracking. 3U6352 on Dec 20–24 yielded 5 HAK–TSN and 3 INC–TFU dates, both unrated. Dec 23 is missing on INC–TFU. No collection, Worker or storage changes.

## 2026-12-24 — Today's aircraft and consistent variant labels

- Both flight-number headings prepend an airline logo sized to 1em. Pages includes the ICAO fallback map alongside airline names. Chrome verified 3U at 1366px and 390px, forced CA fallback and MU without any accessible icon. The heading keeps the flight number alone if all sources fail.
- Route comparison and registration tracking reuse the same 1em logo via AeroLibrary.addFlightLogos. Route chart labels follow the visible dataZoom window and retain image fallback. Verified SHA–PEK (156 flights including nearby airports and reverse legs), paging, B-8331 tracking, and logo click-through in Chrome at 1366px and 390px. 68 pytest and 11 Node tests passed.
- Both flight summaries use AeroLibrary.renderToday. Match the displayed leg and Beijing calendar day, excluding demo rows. Ambiguous registrations suppress the picture. Thumbnails show the aircraft, with no guarantee of photo date or current paint. Click registration for history, photo for original. The browser lazy loads and keeps at most 32 metadata entries for ten minutes.
- FastAPI and the deployed auth Worker expose GET /api/aircraft/{registration}/photo for public Planespotters metadata only. Worker uses manual redirect handling. No D1/KV access, image storage or additional background process. ADSBdb and a JetPhotos gallery link provide fallback. Restarted AeroPattern_WebServer.
- backend/aviation_ref.py provides 67 designators to settings and Pages. Keep the original ICAO keys for analytics, show manufacturer model names throughout. A19N and B773 are distinct. No historical database rewrite. Archive label grouping retains source designations in tooltips and search.
- Use 737 MAX 8 as the visible label for B38M, with Boeing's 737-8 series designation alongside. B738 is 737-800 (NG), including customer designations such as 737-8AS. B38M also covers 737-8200. See https://www.boeing.com/commercial/737max and https://www.boeing.com/Commercial/737ng.
- 68 pytest and 11 Node tests passed. Verified two Chrome layouts (1366 and 390 px), both themes, registration navigation and a real B-8331 photo for 3U6352 HAK to TSN on 2026-12-24. Checked CA1109 (737-700), CA103 (737-800), CA107 (737 MAX 8) and CA1145 (A320neo) on both clients.

## 2026-12-24 — Automatic livery refresh and desktop sync

- cloud_data/liveries.json replaces frontend/liveries.json. build_pages.py copies it to the site root. FastAPI serves /static/liveries.json and prefers a newer checked date from the scheduled sync checkout in data/auto_sync/repo. The local server was restarted.
- GitHub Actions uses the existing collector gate at 02, 08, 14 and 20 BJT (first ten minutes) until the daily check succeeds. A separate update_liveries job writes only the catalog, published on the next Pages build. No new Worker, KV or D1 calls. Run python update_liveries.py for a dry run, add --apply to write. Primary source https://airportwebcams.net/special-liveries/ has minimum count and date checks. Supplementary sources include https://spotterlog.ch/special and 11 Chinese Wikipedia airline pages. Check missing and conflicts for manual review.
- Keep fixed, translations, captions, photos and past when refreshing. A disappearing registration is insufficient evidence of repaint. A conflicting theme remains pending. MU/CZ table status plus matching world data can mark active. Two matching catalogs plus a recent non-demo observation with the same carrier and registration can only mark paired. Unverified registration thumbnails are separate from paint-specific links. Historical records suppress current thumbnails.
- Baseline 327 operators, 1,950 registrations, 197 JetPhotos IDs and 36 Commons file references. Including past themes, 206 registrations have specific photo links. 42 pytest passed. Chrome tested 390px Pages and 1366px desktop, historical filters, separate B-209R links, B-5976 and all 48 operators with B- registrations loading icons via primary or fallback sources. External availability varies.

## 2026-12-24 — Flight history and livery archive

- Both clients use frontend/js/library.js and frontend/css/library.css, copied by build_pages.py. Explicit flight queries only, 25 distinct recent entries per origin in localStorage (aeropattern.flightHistory.v1). No account sync. Automatic initial results and background refresh do not write history.
- frontend/liveries.json is a curated snapshot of https://airportwebcams.net/special-liveries/ (18 Dec 2026), supplemented with historical aircraft from registration-specific JetPhotos pages. Each plane tuple is [model, registration, theme]. Excluded cargo types, fleet-wide and invalid records. 327 airline groups / 1,885 unique registrations, including 714 marked stickers. These are recorded liveries, not proof of current paint. Preserve source links and historical tags during updates.
- Photos load on visibility via Planespotters or ADSBdb / Airport-Data, with registration checks and JetPhotos gallery links. Specific JetPhotos photo IDs live in photos. Kiwi logos use airline codes where known, otherwise initials. External availability varies. B-2002 is the CIIE livery (JetPhotos 9770910). Corrected the old B-2001 seed label without changing flight records or existing watch targets.
- 39 pytest passed. Isolated Chrome tested 390px Pages and 1366px local views, eviction, duplicate promotion, deletion, persistence, model filtering, B-5976 photo fallback and aircraft jump.

## 2026-12-24 — Buffer, archive recovery and monitoring

- Empty successful 24h scans switch to current + preceding hour probes. A sample or failed probe expands immediately, with a full pass at least every two hours when sweeps run normally. No Worker or watchdog cron changes.
- Archive cron retained. The main workflow can call archive.yml independently during the first ten minutes of even BJT hours when overdue, oldest unprocessed date first within retention. A direct archive push still triggers the archive workflow separately.
- Pages data/health.json and Actions warnings expose qualifying input counts, empty streaks, retained rows, archive date and estimated KV buffer reads. The local collector panel shows account KV totals via opt-in ignored data/auto_sync/kv_monitor marker, Windows Wrangler login and cached half-hour analytics. Remove the marker to disable. Warnings at 70% actual reads/writes or 50% projected buffer reads. No tokens in snapshots.
- 38 pytest and 3 Worker tests passed. Simulated 144 empty sweeps requested 8,460 keys vs 54,000. All 106,350 snapshot leg identities matched the local Pages build. Upstream 403/429 restrictions remain.

## 2026-12-22 — Duplicate flight legs

- Run `.\.venv\Scripts\python.exe dedupe_flights.py` to audit SQLite and daily snapshots. Add `--apply` to back up affected stores under ignored `data/dedupe/` and repair. Pull before editing snapshots.
- Match complete date, IATA-normalized number (ignore numeric padding, retain suffix), origin and destination. Keep incomplete routes separate. Prefer source priority, usable aircraft, registration and newer evidence. The radar callsign is preserved. SQLite upserts, collector, archive, snapshot writes, sync and Pages use the comparison.
- Removed 318 / 74 / 4 extra records on Dec 20 / 21 / 22 respectively in each store. Verified all distinct leg keys survived, SQLite quick_check OK, second audit clean, Pages built, 36 tests passed.

## Live Infrastructure Snapshot

| Component | Endpoint / Identifier | Notes |
| --- | --- | --- |
| GitHub Repo | https://github.com/crt2050618/Carol-Rail-Trans | Branch `main` |
| Mobile / Online Edition | https://crt2050618.github.io/Carol-Rail-Trans/ | GitHub Pages, auto-built from `pages_src/` + `cloud_data/` |
| Desktop Local Backend | http://127.0.0.1:8000 | Served by Windows task `AeroPattern_WebServer` (`run_server_silent.py`) |
| Cloud Auth & AI Proxy | https://aeropattern-auth.cloud-auth-worker.workers.dev | Cloudflare Worker `aeropattern-auth` (`cloud_auth_worker/`) |
| Cloudflare D1 Database | `aeropattern-auth-db` (`f52c45ac-ceea-4e91-9dbc-71c609377680`) | Tables: `users`, `user_vault` (AES-256-GCM encrypted API keys) |
| Worker Secrets | `JWT_SECRET`, `VAULT_SECRET` | Stored in Cloudflare Secrets only (never in Git) |
| 24/7 Cloud Collector | `.github/workflows/cloud_collect.yml` | Scheduled at minutes 03/13/23/33/43/53. Actual intervals vary, check last_run_bjt. |
| Independent rolling radar | https://aeropattern-radar.cloud-auth-worker.workers.dev | Separate Worker + KV. GET /{UTC epoch hour}. Deploy from cloud_radar_worker with npx.cmd --yes wrangler deploy. |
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

- [x] **P0 cloud snapshot sync recovery** (`edd4092`)
  - `backend/services/cloud_git.py` serializes sync jobs, checks main and local changes, and restricts outgoing commits to daily snapshots and status. Only this job's rebase is eligible for automatic rollback.
  - Reconcile Git stages 2 and 3 by exact daily `(flight_no, origin)`. Prefer higher SOURCE_PRIORITY then newer captured_at and fill missing fields. Keep distinct origins, including blank ones. Recompute latest daily counts, route percentage, China-related count and days stored. Keep source_counts as collector-run telemetry.
  - `cloud_sync.py` and desktop UI report failures. Pending snapshot commits can be retried after pull/push failures. Tests use disposable local bare remotes and two clones, including a writer racing the second pull.
  - Restarted AeroPattern_WebServer. GET / and /api/watchlist/cloud-status both returned 200. Node syntax check passed for frontend/js/app.js.

- [x] **Automatic mainland flight capture** (`b77242d`)
  - Independent Cloudflare cron collects one adsb.lol type batch every four minutes (four batches, 360 scheduled calls/day). On HTTP 429 it honors Retry-After using a KV pause flag and switches to adsb.fi v3 at 1.2-second intervals, five regions per slot. Keep the actual provider on every buffered batch. Only fresh airborne observations are buffered. No coordinates retained. KV expires after 26 hours.
  - `radar_buffer.py` replays the last 24 hours by Beijing observation date and only fills missing mainland flight keys or missing routes. The daily count uses airport country codes and automatic sources with known aircraft types. Callsign route assignments are inferred, and the observation date may differ from actual departure date.
  - Live Actions snapshot `2f71736` and Pages bundle verified at 2,231 mainland arrivals/departures including 1,231 domestic. Relative to the previous snapshot this was +429 / +245, with zero removed mainland keys. The first run read zero buffer samples during cron activation. This delta measures live collection over time, not a controlled improvement ratio.
  - Worker fallback (`b99d06e`): Cloudflare egress returned 429 on adsb.lol and 403 on adsb.fi. Independent buffering remains best effort and has not produced a verified live sample. Check RADAR last-error, lol-pause and fi-pause without exposing credentials.
  - Actions now also rechecks the domestic grid plus 8 additional points with a 60s budget independent of the Worker. A local dry run against 2f71736 yielded 609 observations, +87 mainland keys (+76 domestic), zero on identical replay. This is a later live sample, not a measured increase in percentage coverage.
  - Check regional_recheck_added, buffer_samples_read, buffer_failed_hours and buffer_added together. Scheduled collection and publication are independent. Data visibility still depends on successful Actions and Pages deployment.

- [x] **Daily archive and airport coverage** (`0943854`, verified snapshot `0a01895`, airport/UI `60cbf0e`)
  - `.github/workflows/archive.yml` attempts yesterday at 05:37, 10:37 and 14:37 UTC. `archive_collect.py` reads two UTC days of adsb.lol prod-0 tar parts, caches compact matches in the Actions cache, and fills missing daily keys only. Uses temporary disk for multi-GB downloads. Successful publication triggers Pages. No new paid services.
  - For 2026-12-20 mainland endpoints rose from 3,834 to 8,913, including mainland domestic 2,543 to 6,680. All 11,176 previous records survived. 5,079 new records had registrations and were tagged source=adsb_lol, capture_method=archive.
  - HKIA actual passenger movement reference, first flight number only, exact directional route match: inbound 62 to 103 of 110, outbound 65 to 109 of 111. Combined 127 to 212 of 221 (57.5% to 95.9%). This measures flight matches, not model accuracy or mainland domestic coverage. No independent mainland-wide denominator. VRS routes and BJT observation dates are inferred. `cloud_data/coverage.json` reports the latest archive day.
  - `airport_feed.py` uses Taoyuan's official CSV, only To Gate/Flew rows with a known model on mainland routes, source airport_tpe. Initial Actions feed yielded zero eligible rows. Local automated fetch identified 40 eligible records and filled 19 missing keys. Added a longer timeout and retry for transient network failures. No paid API, OCR or manual import. Restarted local server and verified both endpoints HTTP 200.

- [x] **Unattended collection guardrails** (`99430a3`)
  - Native schedule remains at :03/:13/:23/:33/:43/:53. GitHub previously reported only three scheduled successes (04:37, 07:49, 10:45 BJT on Dec 21); the following five were push-triggered. Scheduled start times are not guaranteed.
  - Collection and Pages have separate concurrency groups. `cloud_gate.py` skips duplicates within eight minutes and retries non-force publication with snapshot conflict resolution. A failed sweep is retried once. No empty heartbeat when all sources fail.
  - Pages publishes `data/health.json` and checks it while visible. The header flags a delay at 20 minutes. The independent radar Worker checks Pages at :05/:15/:25/:35/:45/:55. Inspect https://aeropattern-radar.cloud-auth-worker.workers.dev/health before claiming dispatch is active. Without GITHUB_DISPATCH_TOKEN it can only monitor.
  - Verified push-triggered snapshot 2fdacdc on Dec 21 at 17:51:49 BJT, Pages health showed 28,379 rows at 17:55:02. The Worker ran at 17:55:10 and read the correct timestamp, but reported authorization_required. A sustained 10-minute cadence is unverified.
  - Dec 21 follow-up: Cloudflare secret configured. The first check at 18:05 returned github_unreachable. Changed GitHub requests to manual redirect handling and added transient retry from the regional cron. At 18:08:24 BJT the Worker reported dispatched and GitHub accepted run 50777038195 two seconds later. Verify /health and the run conclusion separately.
  - One-time authorization via cloud_radar_worker/enable_dispatch.bat. Use a fine-grained GitHub token scoped only to Carol-Rail-Trans, Actions read/write. Enter it only in Wrangler's secret prompt and renew before expiration. Never reuse the desktop Git credential.
  - Tests: node.exe --test tests/watchdog.test.mjs tests/radar_worker.test.mjs (9 passed). Covers transient retry and duplicate suppression.

- [x] **Scrollable route rankings** — Both editions use `frontend/js/route-ranking.js`, copied into Pages by build_pages.py. All flights remain selectable via horizontal drag, touch swipe, the range control or group buttons. Verified 129 SHA/PEK entries at desktop and phone widths in Edge, including final rank and resizing. Pages build and 33 pytest tests passed.

- [x] **Desktop unattended two-way sync** (2026-12-22)
  - Installed `AeroPattern_AutoSync` with `install_auto_sync.bat`. Runs `auto_sync.py` at user logon and every ten minutes, battery allowed, no resident process. Remove with `uninstall_auto_sync.bat`. Cloud collection continues independently while PC is off.
  - Isolated sparse Git checkout and heartbeat under ignored `data/auto_sync/`. Automatic export limits new records to radar and airport feeds, excluding manual, vision, commercial and demo records. Existing manual sync remains separate. The desktop checks status every minute when visible.
  - First run imported 13,362 and published 49. A second pass filled 8 uniquely matched routes. Incremental run imported 204 more. Compared the live Pages bundle at 12:48:59 BJT against SQLite by date, flight, origin, destination and aircraft type, all 48,731 matched. Desktop restarted and HTTP 200 verified. Totals may differ between cycles or for private imports.

## Verified Baseline

- Desktop cache fix: Edge requests at 18:47/18:48 checked the route helper but skipped charts.js. The desktop HTML now requests both with the same `?v=8486a25` suffix. Bump both URLs together when changing either file. Verified both HTTP 200 from the running desktop service.

- **Unit tests**: `.\.venv\Scripts\python.exe -m pytest -q` → **`34 passed, 1 warning`**
  - 2 archive/airport regression tests and 5 radar replay tests plus 3 independent Worker tests via `node.exe --test tests/radar_worker.test.mjs`. No Node build required.
  - 15 new offline Git cases in tests/test_cloud_git.py require Git on PATH. Existing Starlette TestClient deprecation warning remains.
  - Note: `test_account_auth_rules_and_uniqueness` is monkeypatched to isolate from the live Cloudflare Worker and local `data/settings.json`.
- **Cloud AI Vault (`crt2050618`)**:
  - `deepseek`: configured (`deepseek-chat`, masked `sk-d********c4b8`) — PC direct `OK` (~2.6s), Worker proxy `OK` (~0.65s).
  - `gemini`: configured (`gemini-3.5-flash`, masked `AQ.A********gOuw`) — PC direct `OK` (~3.0s), Worker proxy `OK` (~1.29s, zero fallback).
  - `qwen`: **not yet configured** (`has_key: false`).
  - Confirmed: background collectors, autostart server, and browsing make **0 LLM API calls**; keys are only billed on explicit user actions.
- **Mobile build**: `.\.venv\Scripts\python.exe build_pages.py` succeeds cleanly (output `site/` is git-ignored).

## Known Gotchas & Active Friction Points

1. **Cloud sync guards**: Resolve any existing Git operation, tracked changes, untracked cloud_data files or outgoing non-snapshot commits before syncing. If commit fails, review staged snapshots. After an interrupted process, inspect git status and confirm no sync is running before clearing a stale .git/aeropattern-sync.lock directory. Never discard either side of a snapshot conflict.
2. **Free ADS-B China Coverage Ceiling**: `airplanes.live` returns HTTP 403 and `opensky-network.org` times out on the local China network (handled gracefully via fast fail/circuit-breaker; GitHub Actions US runners may still collect extra hits). Free sources remain limited by sparse volunteer ground stations inside mainland China.
3. **PowerShell `.ps1` Policy**: Always invoke `.\.venv\Scripts\python.exe`, `npm.cmd`, `npx.cmd`, or `.bat` scripts — never bare `npm` / `npx`.
4. **Local Autostart Server Has No `--reload`**: After editing backend Python files, restart `AeroPattern_WebServer` to serve changes on `http://127.0.0.1:8000`.
5. **Cloudflare MCP Plugin Scopes**: On this machine the Cloudflare MCP plugin lacked Workers/D1 write scopes, so Worker deployments use `npx.cmd --yes wrangler deploy` inside `cloud_auth_worker/`.

## Open Backlog (Suggested Antigravity ↔ Codex Split)


- [ ] **Verify/test 通义千问 (Qwen) API Key** *(waiting on user)*: Once the user saves an Alibaba Bailian key in Settings, verify PC direct + Cloudflare proxy + D1 sync.
- [ ] **Optional: Sync `model` overrides on mobile Pages UI**: Let `pages_src/js/pages_app.js` display the active provider/model from `state.cloudVault` (including `gemini-3.5-flash` and fallback status) and add a one-tap model selector / connection test button inside the mobile account modal.
- [ ] **Optional: Track `source_counts` & `china_flights_today` in desktop & mobile Cloud Overview UI** so the user can visually monitor daily China capture growth over the next 7–30 days.
- [ ] **Optional: Commercial Aviation History Provider**: Implement `VariFlightStubProvider` / `AeroDataBoxStubProvider` / `Fr24StubProvider` in `backend/services/providers.py` if the user later obtains a paid API key for 100% domestic schedule coverage & historical backfill.
- [ ] **Optional: Git commit/push guard for `AeroPattern_WebServer` & `build_pages.py`** outside the snapshot sync workflow.

## Handoff Checklist (Before Ending Any Agent Session)

1. Run `.\.venv\Scripts\python.exe -m pytest -q` (all tests green).
2. Check `git status -sb` (ensure no `data/`, `.env`, `site/`, `.wrangler/`, or leftover rebase state).
3. If backend files changed, restart `AeroPattern_WebServer` and confirm `http://127.0.0.1:8000` serves HTTP 200.
4. Update `HANDOFF.md` with new commit hash, verified baseline, and any new gotchas.
5. Run `git pull --rebase origin main` (losslessly merging `cloud_data/` if needed) and `git push origin main`.
