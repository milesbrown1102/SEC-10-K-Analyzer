# Evaluation report

All figures were measured on 2026-12-30 on branch `audit/release-readiness`.
Each entry gives the command or file that reproduces it. Figures not listed
here have not been measured, so make no claims about them.

## 1. Data accuracy (hand checks against raw SEC data)

| Check | Raw-data calculation | App | Result |
|---|---|---|---|
| MU revenue growth, latest quarter vs year earlier (XBRL companyfacts) | 366.3% | 366.3% | Match |
| MU market cap and P/E (shares × price, price ÷ TTM EPS) | $789.4B / 9.3 | $789.4B / 9.3 | Match |

These are spot checks on one company. There is no systematic reconciliation
yet (see `ROADMAP.md`).

## 2. Buy score backtest (`POST /backtest/run`, `backend/backtest.py`)

Method: quarterly point-in-time snapshots, with each fact cut off by the date
its filing was made. Forward returns are from Yahoo prices. Measures are
Spearman rank IC with t-statistics, and a top-5 strategy compared with the
equal-weight universe.

The audit found look-ahead in the valuation tercile cut-offs, which had been
computed from the full 2017–2026 sample. They are now computed at each date
from earlier rows only.

| Measure | Before fix | After fix |
|---|---|---|
| Score rank IC, 3-month forward | 0.044 (t 0.99) | **0.026 (t 0.63)** |
| Valuation factor IC | 0.101 | 0.101 |
| Top-5 annualised vs universe | 67.3% vs 51.0% | 66.3% vs 51.0% |
| Quarters top-5 beat universe | 21/35 | **20/35 (binomial p = 0.25)** |
| Top-5 restricted to fully matched rows | 42.7% vs 53.0% | unchanged |
| Scarcity factor IC | 0.03 (t 0.5) | not re-run |

Interpretation: none of these results is statistically significant. The top-5
outperformance comes from a small hindsight universe (companies picked in 2026)
during an AI-infrastructure rally. **The score has no demonstrated predictive
edge.** The valuation factor is the only one with IC above 0.1, and it is not
significant on its own either.

The raw results are in the scratchpad files `bt_before_audit.json` and
`bt_after_audit.json` from this session. To reproduce, run `POST /backtest/run`.

Remaining biases:
- Universe chosen with hindsight (survivorship).
- Score weights set after seeing the v1 results.
- Yahoo prices are adjusted retroactively.

## 3. Signal precision (negation and red flags) (`python test_signals.py`)

| Test | Result |
|---|---|
| Hand-picked negation cases ("no shortage", "do not anticipate constraints", "not experienced", clause breaks with "but"/"however") | 9/9 correct |
| Effect on real filings: constraint sentences dropped as negated, 8 companies | 0 of 73 (the false positives were rare in practice) |
| Legacy accounting red flag on 12 healthy large caps, before | 8/8 tested flagged (all false positives) |
| Same, after | **0/12** false positives |
| Real restatement or non-reliance filers (CIKs 0001309082, 0001173313, 0001854963, 0001414953, 0001979414) | **5/5** flagged |

Limitation: the true-positive set has 5 companies. That is enough to show the
flag still fires, but not enough to estimate recall.

## 4. Disclosure comparison (`python eval_disclosure_diff.py`)

### Synthetic perturbation benchmark

Setup:
- Real risk-factor sections from 10 companies (NVDA, MU, META, MSFT, AAPL, AMZN, VST, CIEN, PWR, ETN).
- In each, 3 edits of each type were made: inserted paragraph, deleted paragraph, rewritten sentence, figures-only change.
- 5 random seeds (7, 11, 23, 42, 99).

| Change type | Detected |
|---|---|
| New paragraph | 140/150 (93%) |
| Removed paragraph | 148/150 (99%) |
| Modified (sentence rewritten) | 118/150 (79%) |
| Figures-only change classed as routine | 141/141 (100%) |
| Precision (reported changes that were real edits) | 547/606 (90%) |
| Identical documents | 0 changes |
| Runtime per comparison | 0.1–0.2 s |

### Real year-over-year pairs

Of 99 paragraphs reported as "new", 0 had a close match in the prior year
(difflib ratio ≥ 0.8). So there were no obvious mis-pairings. This bounds one
failure mode only, and is not a full precision measure.

Examples of material findings:
- NVDA: new risk factors on counterparty risk in commercial arrangements, the Groq licence, foreclosure from China, and the GAIN AI Act.
- MU: new disclosure of top-ten-customer concentration.

Not yet measured:
- Agreement with human-labelled "material change" judgements.
- Behaviour on 10-Q pairs at scale.
- Banks and other filers whose sections fall back to full text.

Known defect: a change is sometimes shown under the wrong heading (for
example, an NVDA acquisitions paragraph under a climate heading).

## 5. API and security (`python test_api.py`)

| Test | Result |
|---|---|
| A foreign origin can read responses | No |
| A cross-site POST, by `Origin` or `Sec-Fetch-Site` | 403 |
| A same-origin POST, or one with no browser headers | 200 |
| Invalid inputs (12 cases: tickers, CIKs, dates, ranges, enum values) | All 422 |
| Follow create, list and delete round trip | Pass |
| Freshness rules (13F deadline, insider window anchoring) | Pass |

## 6. Test inventory

There are 11 suites (`test_*.py`). All pass in three settings:
- in the working tree;
- with outbound HTTP blocked;
- in a clean copy of the repo with no local cache;
- in a fresh virtual environment built from `requirements.txt` and `requirements-dev.txt` alone.

CI (`.github/workflows/ci.yml`) runs the same suites and the web build. Its
first run on GitHub happens on the next push.

## 7. Bankruptcy model (`~/Bankruptcy/bankruptcy-prediction`)

This model was evaluated for transfer to US companies and rejected:
- It was trained on the Taiwan Economic Journal dataset (1999–2009).
- Its 95 features are pre-normalised to 0–1 by a transform the dataset does not document.
- No mapping from US XBRL tags reproduces those features.

So any score it gave a US company would be uncalibrated. It is not integrated.
`ROADMAP.md` describes a US-labelled replacement.
