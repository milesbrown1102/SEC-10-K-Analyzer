# backend/freshness.py
"""
How current is each dataset? The audit found stale data shown as if current
(a 13F quarter two months out of date) and an insider view that was silently
empty because the source data ended before the requested window. Every page
can ask here and say so.
"""

import time
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import (
    backtest, db, industry_radar, insider_trading, institutional_holdings, opportunities,
)

DAY = 86400


def _next_quarter_end(d: date) -> date:
    m = ((d.month - 1) // 3 + 1) * 3 + 3
    y = d.year + (m > 12)
    m = m - 12 if m > 12 else m
    return date(y, m % 12 + 1, 1) - timedelta(days=1) if m != 12 else date(y, 12, 31)


def thirteen_f_status(quarter_end: Optional[str], today: Optional[date] = None) -> Dict:
    """Pure function. 13Fs are due 45 days after quarter end; is a newer quarter out?"""
    today = today or date.today()
    if not quarter_end:
        return {"stale": True, "note": "No 13F data loaded yet."}
    nxt = _next_quarter_end(date.fromisoformat(quarter_end))
    due = nxt + timedelta(days=45)
    if today > due + timedelta(days=3):
        return {"stale": True, "note": f"Showing the quarter ended {quarter_end}. Filings for the quarter ended "
                                       f"{nxt.isoformat()} were due by {due.isoformat()}: refresh 13F data."}
    return {"stale": False, "note": f"Latest available quarter (ended {quarter_end})."}


def insider_window(days: int, today: Optional[date] = None) -> Dict:
    """
    SEC publishes market-wide insider data quarterly, weeks after quarter end.
    If the requested window runs past the data, anchor it to the last covered
    day and say so, instead of returning a silently empty list.
    """
    today = today or date.today()
    covers = insider_trading.bulk_covers_through()
    if not covers:
        return {"as_of": today.isoformat(), "covers_through": None, "note": "Insider data not loaded yet."}
    gap = (today - date.fromisoformat(covers)).days
    if gap > 7:
        return {"as_of": covers, "covers_through": covers,
                "note": f"SEC's market-wide insider data currently runs to {covers}; the next quarterly file is "
                        f"published after quarter end. Showing the {days} days to {covers}. Newer purchases appear "
                        f"for the companies you follow and score, which are checked filing by filing."}
    return {"as_of": today.isoformat(), "covers_through": covers, "note": None}


def report() -> List[Dict]:
    now = time.time()
    out: List[Dict] = []

    def item(name, ts, max_days, note=None, stale=None):
        age = (now - ts) / DAY if ts else None
        out.append({"dataset": name, "updated_at": ts, "age_days": round(age, 1) if age is not None else None,
                    "stale": stale if stale is not None else (age is None or age > max_days), "note": note})

    runs = [r for r in db.list_scan_runs(20) if r["status"] == "completed"]
    item("Bottleneck scan", runs[0]["finished_at"] if runs else None, 8)
    inst = institutional_holdings.get_latest_report()
    q = thirteen_f_status(inst.get("quarter_end") if inst else None)
    item("Fund holdings (13F)", inst["generated_at"] if inst else None, 8, q["note"], q["stale"] or None)
    w = insider_window(90)
    item("Insider purchases (market-wide)", None, 8, w["note"] or f"Data through {w['covers_through']}.",
         stale=bool(w["note"]))
    radar = industry_radar.get_latest_report()
    item("Scarcity radar", radar["generated_at"] if radar else None, 8)
    opp = opportunities.get_latest_report()
    item("Industry ranking", opp["generated_at"] if opp else None, 8)
    bt = backtest.get_latest_report()
    item("Score backtest", bt["generated_at"] if bt else None, 120)
    return out
