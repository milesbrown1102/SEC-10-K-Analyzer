# Implementation status

Last updated 2026-12-30, on branch `audit/release-readiness`.

Status key:
- **Tested**: automated tests or measured evaluation exist.
- **Implemented**: works in the app, but there are no automated tests.
- **Partial**: works with known gaps.
- **Proposed**: not built.
- **Blocked**: needs an owner decision, money or data access.

| Capability | Status | Evidence / notes |
|---|---|---|
| Point-in-time XBRL fundamentals | Tested | `test_backtest.py`, `test_pass3_integration.py`; hand checks in `EVALUATION_REPORT.md` §1 |
| Section extraction (Items 1A and 7) | Partial | Verified manually on 13 filers; no fixture tests; banks fall back to full text |
| Bottleneck scanner and buy score | Tested | `test_scanner_integration.py`, `test_pass3_integration.py`, `test_signals.py`; no predictive edge (§2) |
| Score backtest | Tested | Leakage fixed; `test_backtest.py` |
| Scarcity radar and its backtest | Tested | `test_industry_radar.py`, `test_radar_backtest_and_insiders.py` |
| 13F smart money | Tested | `test_institutional_holdings.py`; staleness flagged |
| Insider buying | Tested | `test_radar_backtest_and_insiders.py`; market-wide view anchored to SEC coverage |
| Deals and "what happened next" | Tested | `test_aftermath.py` |
| Industry "what's next" ranking | Implemented | Endpoint verified live |
| Alerts (follows, monitor, briefs, email) | Tested | `test_alerts.py`; monitor runs only while the backend runs |
| **Disclosure comparison** | Tested | `test_disclosure_diff.py`, `eval_disclosure_diff.py` (§4); web: Company page → "What changed in their disclosures" |
| Data freshness | Tested | `/freshness`, Overview banner; `test_api.py` |
| API security (CORS, write guard, validation) | Tested | `test_api.py` |
| CI | Implemented | `.github/workflows/ci.yml`; passes locally and in a fresh environment; first GitHub run pending |
| Legacy Streamlit app | Partial | Red flags fixed and tested; LLM context still truncated |
| Outcome-calibrated signals (8-K labels) | Proposed | `ROADMAP.md` phase 2 |
| US distress model | Proposed | The Taiwan model was rejected (§7) |
| Knowledge graph | Proposed | Phase 4 |
| Research assistant with citations | Proposed | Phase 4 |
| Accounts, roles and billing | Proposed | Phase 3; billing is design-only, with no transactions |
| Licensed price data | **Blocked** | Needs the owner's choice of vendor and approval to pay |
| Remove email from git history | **Blocked** | Destructive rewrite plus force push; needs the owner's approval |
| `.env` with a real SEC contact | **Blocked** | The owner must create it; automated tools must not write personal data |

## Continuation instructions (for the next session)

1. **Check out the branch:** `git checkout audit/release-readiness`. Run all 11 suites:
   ```bash
   for t in test_*.py; do python "$t" || break; done
   ```
   Then build the web app: `cd web && npm run build`.
2. **Start the backend:**
   ```bash
   uvicorn backend.main:app --port 8000 --reload --reload-dir backend
   ```
   Open http://127.0.0.1:8000/app.
   - Editing files in `backend/` restarts the server and pauses any running job.
   - After a restart, the scheduler starts overdue refreshes within 2 minutes, one job per 30-minute check.
3. **Next engineering task:** the human-labelled disclosure-change set (`ROADMAP.md` phase 1). After that, the 8-K event labels for phase 2.
4. **Rules for automated work:**
   - Never write the owner's email anywhere.
   - Never merge pull requests.
   - Ask before destructive git operations, paid services or external deployments.
