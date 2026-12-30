# Architecture

```
SEC EDGAR ───────┐  (XBRL companyfacts, submissions, filing documents,
OpenFIGI ────────┤   full-text search, current-filings feed, Form 345 and 13F datasets)
Yahoo prices ────┤
                 ▼
      backend/sec_utils.py  (rate-limited, cached HTTP; SEC_USER_AGENT)
                 │
      SQLite cache  sec_analyzer_cache.db  (WAL; backend/db.py)
                 │
   ┌─────────────┼──────────────────────────────────────────┐
   │ Analysis modules (pure Python, unit-tested)             │
   │  point_in_time   – facts as of a date, by filed date    │
   │  scoring         – buy score, valuation terciles        │
   │  backtest        – quarterly PIT snapshots, rank IC     │
   │  bottleneck_detector, industry_radar, radar_backtest    │
   │  supplier_matcher, capex_pipeline, deal_monitor,        │
   │  aftermath       – deals and "what happened next"       │
   │  institutional_holdings (13F), insider_trading (345)    │
   │  opportunities   – industry "what's next" ranking       │
   │  company_profile – case for / against                   │
   │  disclosure_diff – paragraph-level filing comparison    │
   │  negation        – shared negation rules                │
   │  freshness       – dataset staleness rules              │
   │  alerts          – follow list, monitor, briefs, email  │
   └─────────────┬──────────────────────────────────────────┘
                 ▼
      backend/main.py  FastAPI "Milestone API"
        • security.py: CORS allow-list + cross-site write guard
        • background jobs with single-flight locks
        • threads: alert monitor, weekly auto-refresh scheduler
        • serves the built web app at /app
                 ▼
      web/  React + TypeScript + Vite + Tailwind + Recharts + TanStack Query
        pages: Overview, Scanner, Company, Industries, Radar,
               SmartMoney, Alerts, TrackRecord
```

## Key design decisions

- **Point-in-time correctness.** Each XBRL fact is used only from its `filed` date onward. Backtest valuation cut-offs come from earlier rows only (fixed in the audit).
- **Cache everything.** SEC responses and derived reports are cached in SQLite, keyed by version strings (for example `DIFF_VERSION`, `SIGNAL_CACHE_VERSION`). Bumping a version string invalidates the stale entries.
- **Pure functions plus thin endpoints.** The logic lives in modules that tests can import without the server or network. `main.py` only validates input, runs jobs and serialises results.
- **Explain, don't predict.** Every score and alert carries its "why" text and the source filing URLs.

## Disclosure comparison pipeline (`backend/disclosure_diff.py`)

1. Find the two filings of the same form type (`comparable_filings`). Extract the section with `universal_section_extractor`.
2. **Split into paragraphs.** Page-break continuations are rejoined. Headings are detected. Bullets are attached to the paragraph that introduces them. Page furniture and footers are dropped.
3. **Normalise.** Numbers and dates are masked, so figure-only edits can be recognised as routine.
4. **Match paragraphs.** Exact matches first. Then TF-IDF cosine on 1–2-grams. For borderline pairs (scores 0.15–0.5), a difflib word ratio is also computed and the higher score is used. Pairing is greedy one-to-one, with a threshold of 0.5.
5. **Classify** each change as new, removed, modified or routine. Show a word-level diff. Tag it with keyword categories. Rank by a materiality heuristic.
6. Cache the result per version, CIK, prior filing, current filing and section.

## Legacy

`app_beautiful_final.py` is the original Streamlit app. It uses
`intelligent_inference_engine.py`, `SEC10K.py` and a local Ollama LLM. It still
works, but new work goes into the FastAPI backend and React app. `archive/`
holds unused modules kept for reference.
