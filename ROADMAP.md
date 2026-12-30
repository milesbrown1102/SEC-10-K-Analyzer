# Roadmap

The phases are ordered by what makes the product trustworthy first and
sellable second. Status is tracked in `IMPLEMENTATION_STATUS.md`.

## Phase 1: Trust (in progress)
- [x] Fix the backtest leakage; report honest results.
- [x] Handle negation in keyword signals.
- [x] Make data freshness visible.
- [x] Disclosure comparison for risk factors and MD&A, with a benchmark.
- [ ] **Human-labelled evaluation set for disclosure changes.** 200 changes across 20 companies, each labelled material or not, then measure precision@10.
- [ ] Fix changes shown under the wrong heading: carry the nearest preceding heading through matching.
- [ ] Systematic data reconciliation: about 50 companies × 5 metrics, app vs raw XBRL, run in CI against cached fixtures.

## Phase 2: Outcome-calibrated signals
- [ ] **Event labels from 8-K items:** 1.03 (bankruptcy), 4.02 (non-reliance or restatement), 2.06 (impairment), 4.01 (auditor change). All are available point-in-time from the submissions JSON.
- [ ] **Case-control study:** do disclosure-change features (new risk factors, going-concern language, liquidity categories) appear more often in the 12 months before these events than in matched controls? Report lift with confidence intervals. Ship a feature as a signal only if its lift holds out of sample.
- [ ] **US distress model**, to replace the Taiwan model:
  - Altman Z and Ohlson O computed from XBRL as baselines.
  - A logistic model labelled with 8-K 1.03 events, trained and tested on time-split data, with calibration plots.
  - Report AUC and Brier score against the baselines.
- [ ] Re-test the buy score on a broader universe chosen without hindsight (for example, all filers above a market-cap floor at each date).

## Phase 3: Commercial foundations
- [ ] **Licensed market data.** Candidates: Polygon, Tiingo, Nasdaq Data Link, EOD Historical. Compare cost and redistribution terms, then **ask the owner before buying anything**.
- [ ] **Accounts and roles:**
  - Email and password or OAuth, with server-side sessions.
  - Roles: viewer, analyst, admin.
  - Per-user follows and alerts, with a tenant ID on every user-data row.
- [ ] **Billing (design only until approved):**
  - Stripe Checkout and Customer Portal in test mode.
  - An entitlements table (plan → feature flags, alert limits, follow limits), checked server-side on every gated endpoint.
  - Signed webhook verification.
  - No live keys and no real charges without explicit approval.
- [ ] **Infrastructure:**
  - Postgres in place of SQLite.
  - A separate worker for scans and the alert monitor.
  - Docker image, HTTPS, backups and uptime monitoring.
- [ ] Legal: terms of use, a "not investment advice" disclaimer, and a privacy policy.

## Phase 4: Research experience
- [ ] **Knowledge graph:** company ↔ supplier ↔ customer ↔ fund ↔ insider. Built from existing supplier matches, 13F, Form 4 and deal data. Every edge cites its filing.
- [ ] **Research assistant:**
  - Retrieval over filing sections, with answers that must cite paragraph IDs.
  - Evaluated on a question set for citation accuracy and refusal when evidence is missing.
- [ ] Earnings extraction from 8-K Item 2.02 exhibits for faster alerts.
- [ ] Research-terminal layout: watchlists, saved comparisons, exports.

## Explicitly out of scope until evidence supports it
- Marketing the buy score as predictive.
- Price targets or trade recommendations.
