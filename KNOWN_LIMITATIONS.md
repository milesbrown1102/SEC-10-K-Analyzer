# Known limitations

These are the limitations an informed user should know about. Each one is
current as of 2026-12-30.

## Data
- **Prices come from Yahoo Finance (yfinance).** Its terms do not permit commercial use, and the history is retroactively adjusted. Every return, market cap and P/E depends on it.
- **Fiscal Q4 is not reported as a standalone quarter in XBRL.** Quarter-level views may lack Q4 or rely on annual figures.
- **Foreign filers (20-F, IFRS) are not supported.**
- **13F data is quarterly and lags by up to 45 days.** The quarter shown is labelled, and the app flags it as stale once the next filing deadline has passed.
- **SEC's market-wide insider dataset is quarterly.** The market-wide insider view is anchored to the last quarter covered and says so. Companies you follow are checked filing by filing, so they are current.
- **Some datasets are refreshed weekly by an in-process scheduler.** Refreshes happen only while the backend is running. Check `/freshness` or the banner on Overview.

## Signals and scores
- **The buy score has no demonstrated predictive edge.** Rank IC is 0.026 (t 0.63), and the top-5 beat the universe in 20/35 quarters (p = 0.25). Treat it as a screen, not a forecast. See `EVALUATION_REPORT.md`.
- **The backtest universe was chosen with hindsight,** and the score weights were tuned after seeing early results.
- **Bottleneck, scarcity and deal signals are keyword and phrase rules.** They handle simple negation ("no shortage", "do not expect constraints") but not sarcasm, hedging, conditionals ("if shortages occur"), or negation more than 60 characters away.
- **"Sentiment" is not modelled.** The legacy Streamlit app's LLM summary sees only the first 2,000 characters of each section, and its "analyst sentiment" is drawn from a single web snippet.
- **Deal extraction can pick up noise** from press-release boilerplate.

## Disclosure comparison
- **It covers only risk factors and MD&A in 10-K and 10-Q filings.** Each section must be at least 2,000 characters; banks often fall back to full text and are rejected.
- **Recall on synthetic edits:** 93% for new paragraphs, 99% for removed ones, and 79% for rewritten sentences. Precision is 90%. Small rewrites (under 2% of words) are treated as unchanged by design.
- **A change can be shown under the wrong heading.**
- **"Materiality" is a heuristic ranking,** not a legal or accounting judgement.

## Distress and bankruptcy
- **There is no distress model.** The Taiwan bankruptcy model is not transferable to US companies (see `EVALUATION_REPORT.md` §7).

## Product
- **Single user only:** no accounts, no per-user data, no billing.
- **Alerts stop when the backend process stops.** There is no supervisor.
- **Email alerts need SMTP settings in `.env`.**
- **Nothing in the app is investment advice.**
