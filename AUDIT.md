# Pre-launch engineering audit

Branch `audit/release-readiness`, from `master` @ `bea2224`. Audit date 2026-12-30.
Method: read the source, ran every test suite, started the backend, called every
GET endpoint with live data, ran adversarial requests against the API, and
re-derived key numbers by hand from raw SEC data. Grades count only what was
verified; anything not exercised scores nothing.

Status after fixes: see `IMPLEMENTATION_STATUS.md` and `EVALUATION_REPORT.md`.

## Evidence gathered

| Check | Result |
|---|---|
| 8 test suites (47 tests at audit start; now 11 suites, 74 tests) | All pass. Almost all are offline unit tests; there were no API, security or end-to-end tests. |
| Web build (`tsc` + `vite`) | Passes. |
| Backend running at audit start | **No.** Down since an earlier restart, so alerts and weekly refreshes had silently stopped. |
| 34 GET endpoints, live data | All 200. Slowest `/scanner/track-record` 9.6 s (per-ticker price lookups). |
| Revenue growth, MU latest quarter, recomputed by hand | 366.3% = app 366.3% |
| Market cap and P/E, MU, by hand | $789.4B / 9.3 = app $789.4B / 9.3 |
| Negated sentence "We have not experienced any shortage of GPUs and do not anticipate supply constraints" | **Flagged as an AI-compute bottleneck** (false positive) |
| Main app red-flag scanner on "there was no material weakness" | **Flagged as an accounting concern** (false positive on near-universal boilerplate) |
| CORS from `https://evil.example` | **`access-control-allow-origin: *`**: any website can read follows, alerts, reports |
| Cross-site `POST /radar/run` with `Content-Type: text/plain` | **Started a job** (no preflight, no origin check) |
| Path traversal `/app/../../etc/passwd` and encoded variants | Safe: returns `index.html` |
| `?filing_date=notadate`, `?years=100000` | **HTTP 500** (unhandled exceptions) |
| `POST /follows` with CIK `x`, kind `admin`, name `<script>` | **Accepted and stored** (test row removed afterwards) |
| Repository visibility | **Public**; the owner's email is hard-coded in `backend/sec_utils.py` (SEC contact header) and in history |
| Streamlit binding | `0.0.0.0:8501`: reachable from the local network |
| Market-wide insider clusters (`/insiders/clusters`) | **Empty, silently.** Quarterly data ends 2026-09-30; the 90-day window ends today. |
| 13F report | Shows Q2 2026 although Q3 13Fs were due 2026-11-14; no staleness warning anywhere. |
| Backtest valuation cut-offs | **Look-ahead:** 6.75 / 2.24 were taken from the full 2017-2026 sample and applied from 2017. |
| Dead code | 9 modules (~2,700 lines) imported by nothing, including `app.py`, a stale copy of the main app. |
| Bankruptcy model (`~/Bankruptcy`) | Features are the Taiwan dataset's pre-normalised 0-1 values with an undocumented transform; no mapping from US XBRL exists. Not transferable. |

## Grades (0-100, before fixes)

Each subsystem was scored against the stated criteria; points only for verified behaviour.

| Subsystem | Acceptance criteria | Grade | Why |
|---|---|---|---|
| SEC ingestion and point-in-time data | Correct values vs raw data; filed-date cut-offs; tag switching; splits | **72** | Hand checks match; PIT by `filed`; tag-switch and split bugs fixed earlier. Gaps: fiscal Q4 not standalone, foreign filers (20-F/IFRS) unsupported, prices from unlicensed Yahoo. |
| Section extraction | Real Item 1A / 7 spans on diverse filers | **70** | Verified on 13 filers; banks fall back to full text. No regression test against real filings. |
| Bottleneck / scarcity detectors | Precise on real text; handles negation; validated | **40** | Negation false positives confirmed; keyword cues; scarcity factor IC 0.03 (t 0.5). |
| Buy score and backtest | No leakage; honest stats; reproducible | **38** | IC math unit-tested and correct; but cut-off leakage, weights chosen after seeing v1 results, hindsight universe; score IC 0.044, t 0.99. |
| Scarcity radar and its backtest | Correct aggregation; bias disclosed | **50** | Quarter-weighted stats correct and tested; phrase matching without negation; 13% of events lack prices (survivorship). |
| 13F and insider data | Correct holdings maths; fresh; complete | **50** | Unit normalisation and split checks verified; market-wide insider view silently empty; staleness invisible. |
| Deals / "what happened next" | Correct counterparty; amounts; explanations | **55** | Party rules tested on real filings (Intel/NVIDIA $5.0B correct); residual noise from press releases. |
| Alerts | Detects filings; useful briefs; resilient | **50** | Pipeline verified on real filings; monitor dies with the backend; live 8-K scan never observed in production. |
| Company profile / case for-against | Every claim traceable | **60** | Rule-based, cites data; standalone score omits mega-cap factors. |
| Web app | Renders; states; accessibility | **62** | All pages render with live data; minimal error states; no auth. |
| Legacy Streamlit main app | Accurate analysis | **25** | LLM sees the first 2,000 characters of each section; red flags ignore negation; one-snippet "analyst sentiment"; dead duplicate code. |
| Security | No cross-origin data access; validated input; no PII exposure | **15** | All four failed (above). |
| Testing | Unit, API, security, end-to-end, CI | **35** | Offline unit tests only; no CI. |
| Operations / deployment | Reproducible, observable, recoverable | **20** | Manual `start.sh`; no Docker, CI, health monitoring or backups. |
| Commercial readiness | Accounts, entitlements, billing, licensing | **5** | Single-user; no auth; Yahoo data not licensed for commercial use. |

## Prioritised defects

Critical
1. Any website can read the API's data (CORS `*`).
2. Any website can start jobs (no origin check on state-changing requests).

High
3. Owner's email in a public repository.
4. Look-ahead in backtest valuation cut-offs (inflates reported results).
5. Detectors and red-flag scanner ignore negation (confirmed false positives).
6. Invalid input causes 500s; follow list accepts invalid records.
7. Stale or empty data shown without warning (insider clusters, 13F quarter).
8. Streamlit reachable from the LAN.

Medium
9. Dead code and a stale duplicate app.
10. No API/security tests, no CI.
11. Backend down = alerts and refreshes stop, unnoticed.

Low
12. `/scanner/track-record` 9.6 s.

## Fixes applied and re-tested

| # | Defect | Fix | Re-test evidence |
|---|---|---|---|
| 1 | CORS `*` | CORS limited to the app's own origins (`backend/security.py`, override with `MILESTONE_ALLOWED_ORIGINS`) | Live: `Origin: https://evil.example` gets no `access-control-allow-origin`. `test_api.py` |
| 2 | Cross-site writes | `CrossSiteWriteGuard` refuses POST/DELETE whose `Origin` or `Sec-Fetch-Site` shows another site | Live: cross-site `POST /radar/run` → 403, also with only `Sec-Fetch-Site: cross-site`; same-origin and curl → 200. `test_api.py` |
| 3 | Email in public repo | Removed from code; SEC contact now read from `SEC_USER_AGENT` in an untracked `.env` | `git grep` finds no email in tracked files; SEC accepted the generic agent (HTTP 200). **Still in git history** (rewrite needs owner approval). |
| 4 | Backtest look-ahead | Valuation cut-offs recomputed each date from earlier rows only | 2017-18 rows now get 0 valuation points (too little history). Score IC 0.044 → 0.026 (t 0.63). See `EVALUATION_REPORT.md` |
| 5 | Negation ignored | `backend/negation.py` used by bottleneck cues and legacy red flags; accounting patterns rewritten | 9/9 negation cases; red flags: 0/12 false positives on large caps (was 8/8), 5/5 on real restatement filers. `test_signals.py` |
| 6 | 500s / bad records | Pydantic + path/query validation on every endpoint | 12 invalid inputs → 422 (`test_api.py`); live `filing_date=notadate`, `years=100000`, bad follow → 422 |
| 7 | Silent stale data | `/freshness` endpoint, Overview banner, insider window anchored to SEC data coverage with a note; scheduler first check 2 min after start (was 30) and logs failures | `/insiders/clusters` 0 → 243 results with explicit "as of 2026-09-30" note; freshness rules unit-tested |
| 8 | Streamlit on LAN | `start.sh` binds 127.0.0.1 | Script inspected |
| 9 | Dead code | 9 modules moved to `archive/` | All remaining modules import; all Streamlit pages render with 0 exceptions |
| 10 | No API tests / CI | `test_api.py`, `test_signals.py`, `test_disclosure_diff.py`, `.github/workflows/ci.yml`; `requirements.txt` was missing scikit-learn and scipy | 11 suites pass, including in a clean copy with the network blocked |

Not fixed: #11 (alerts stop when the backend stops: needs a process supervisor, see `DEPLOYMENT.md`), #12 (slow track record).

## Grades after fixes

| Subsystem | Before | After | Basis for the change |
|---|---|---|---|
| SEC ingestion | 72 | 73 | Contact header configurable; no data-path changes |
| Section extraction | 70 | 70 | Unchanged |
| Bottleneck / scarcity detectors | 40 | 48 | Negation handled and tested; still keyword-based and unvalidated (0 of 73 real constraint sentences changed, so the practical effect is small) |
| Buy score and backtest | 38 | 50 | Leakage removed; the honest result is no statistically significant edge, and the report says so |
| Scarcity radar | 50 | 50 | Unchanged |
| 13F and insiders | 50 | 62 | Staleness visible; insider view no longer silently empty |
| Deals | 55 | 55 | Unchanged |
| Alerts | 50 | 50 | Unchanged; still depends on the backend staying up |
| Company profile | 60 | 60 | Unchanged |
| **Disclosure comparison (new)** | n/a | **65** | Benchmarked: 93% new / 99% removed / 79% modified recall, 90% precision on synthetic edits; 0/99 spurious "new" on real pairs. No human-labelled evaluation yet; some changes shown under the wrong heading |
| Web app | 62 | 66 | Disclosure changes view; freshness warnings |
| Legacy Streamlit app | 25 | 35 | Red flags fixed, LAN exposure closed, dead code archived; LLM still sees only 2,000 characters per section |
| Security | 15 | 58 | Cross-origin read/write closed, input validated, email out of the tree. No authentication; email in history |
| Testing | 35 | 58 | API, security, signal and diff tests; benchmark script; CI defined (passes locally, first GitHub run pending push) |
| Operations | 20 | 30 | Freshness monitoring, scheduler fix, error logging, CI. No container, supervisor or backups |
| Commercial readiness | 5 | 5 | No accounts, billing or licensed price data |

## Release-readiness verdict

**Not ready for paying customers.** Fit for single-user research on
`127.0.0.1`. Blockers for a commercial launch, in order:

1. **Licensed price data.** Yahoo Finance (yfinance) terms do not permit commercial use; every return, P/E and market cap depends on it.
2. **Authentication and per-user data.** One shared follow list and alert inbox; no accounts, roles or tenancy.
3. **No proven edge.** The buy score's rank IC is 0.026 (t 0.63); top-5 beat the universe in 20/35 quarters (p = 0.25). It cannot be sold as predictive.
4. **Operations.** No supervisor (alerts stop with the process), no container, no backups, no monitoring beyond `/freshness`.
5. **Owner's email in public git history** (needs an approved history rewrite).

What is defensible today: point-in-time SEC data handling (hand-checked), the
disclosure-comparison engine (benchmarked), and transparent reporting of what
does and does not work.
