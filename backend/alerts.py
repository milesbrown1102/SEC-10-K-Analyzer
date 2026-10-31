# backend/alerts.py
"""
Alerts: when someone you follow files with the SEC, know within about a
minute, with a brief on what it says and whether anything in it is worth
acting on.

How it works:
- Every POLL_SECONDS the monitor reads EDGAR's "current filings" feed — one
  request covering every filer. Each filing lists all its parties with
  their CIK and role, so people (Form 4 reporting owners), funds and
  companies are all matched the same way.
- Every new 8-K from ANY company with a deal item is also read for a
  followed name acting as investor or counterparty. Giants rarely file
  their own deals (a $5B stake isn't material to NVIDIA) but the company
  receiving the money must, so this is how those deals surface.
- After downtime, catch_up() walks each follow's filing list for anything
  missed, since the live feed only reaches back a few hours.

Each match gets a form-specific brief, an importance rating, and research
on the companies involved. Importance decides who gets interrupted:
HIGH and MEDIUM notify; LOW is routine and just lands in the feed.

Honest limits:
- "Immediately" means immediately after the SEC publishes. The law allows
  filers a delay: Form 4 two business days, 8-K four, 13F 45 days after
  quarter end. An alert can't beat the filing.
- It only runs while the backend runs.
- Verdicts are rule-based research prompts, not recommendations. Prices
  at alert time are recorded so each alert's outcome can be checked.
"""

import html
import json
import os
import re
import smtplib
import subprocess
import threading
import time
import traceback
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Dict, List, Optional

import requests

from . import (
    aftermath, bottleneck_detector, company_profile, db, deal_monitor, institutional_holdings,
    point_in_time as pit, sec_utils,
)

POLL_SECONDS = 45
MAX_FEED_PAGES = 6
FEED_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type={type}&company=&dateb="
            "&owner=include&start={start}&count=100&output=atom")
HIGH, MEDIUM, LOW = "high", "medium", "low"
_ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}

# Forms worth a brief. Anything else (prospectus supplements, Form 3s,
# proxy add-ons) is ignored so the feed stays readable.
FORMS = {
    "4", "4/A", "144", "8-K", "8-K/A", "10-K", "10-K/A", "10-Q", "6-K", "20-F", "13F-HR", "13F-HR/A",
    "SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G",
    "SCHEDULE 13G/A", "S-1", "S-1/A", "424B4", "F-1",
}
DEAL_ITEMS = {"1.01", "2.01", "3.02", "7.01", "8.01"}
ITEM_LABELS = {
    "1.01": "signed a material agreement", "1.02": "ended a material agreement",
    "2.01": "completed an acquisition or sale", "2.02": "reported earnings",
    "2.03": "took on a financial obligation", "2.05": "announced restructuring costs",
    "2.06": "recorded an impairment", "3.02": "sold shares privately",
    "4.02": "said past financials shouldn't be relied on", "5.02": "changed directors or officers",
    "7.01": "shared information with investors", "8.01": "reported another event",
}


def _init_tables() -> None:
    with db._connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS follows (
            cik TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, ticker TEXT,
            aliases TEXT, added_at REAL NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            accession TEXT NOT NULL, follow_cik TEXT NOT NULL, follow_name TEXT NOT NULL,
            form TEXT NOT NULL, filer_name TEXT, filing_url TEXT, filed_at TEXT, detected_at REAL NOT NULL,
            match_type TEXT NOT NULL, status TEXT NOT NULL, importance TEXT, headline TEXT,
            brief TEXT, is_read INTEGER NOT NULL DEFAULT 0, notified_at REAL,
            UNIQUE (accession, follow_cik))""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_time ON alerts (detected_at DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS alert_seen (
            accession TEXT PRIMARY KEY, seen_at REAL NOT NULL)""")


_init_tables()


# =============================================================================
# Follow list
# =============================================================================

def list_follows() -> List[Dict]:
    with db._connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM follows ORDER BY kind, name")]
    for r in rows:
        r["aliases"] = json.loads(r["aliases"] or "[]")
    return rows


def add_follow(cik: str, name: str, kind: str, ticker: Optional[str] = None,
               aliases: Optional[List[str]] = None) -> None:
    with db._connect() as conn:
        conn.execute("""INSERT OR REPLACE INTO follows (cik, name, kind, ticker, aliases, added_at)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (cik.zfill(10), name, kind, ticker, json.dumps(aliases or []), time.time()))


def remove_follow(cik: str) -> None:
    with db._connect() as conn:
        conn.execute("DELETE FROM follows WHERE cik = ?", (cik.zfill(10),))


def seed_defaults(session: requests.Session) -> int:
    """First run: the six giants and the default tracked funds."""
    if list_follows():
        return 0
    from .opportunities import GIANTS
    n = 0
    for t in GIANTS:
        cik = sec_utils.get_cik_for_ticker(t, session)
        if cik:
            name = aftermath.company_profile(cik, session).get("name") or t
            add_follow(cik, name, "company", t, aftermath.aliases_for(t, cik, session))
            n += 1
    for m in institutional_holdings.MANAGERS:
        if m["default"]:
            add_follow(m["cik"], m["name"], "fund", None, [m["name"]])
            n += 1
    return n


def parse_name_results(page: str) -> List[Dict]:
    """Pure function. EDGAR's name-search HTML, or the single filer's page it redirects to."""
    rows = re.findall(r"CIK=(\d+)[^>]*>\d+</a></td>\s*<td[^>]*>(.*?)</td>", page, re.S)
    out = [{"cik": c.zfill(10), "name": html.unescape(re.sub(r"<[^>]+>", " ", n)).split("  ")[0].strip()}
           for c, n in rows]
    if not out:
        one = re.search(r'class="companyName">\s*(.*?)\s*<acronym.*?CIK=(\d+)', page, re.S)
        if one:
            out = [{"cik": one.group(2).zfill(10), "name": html.unescape(one.group(1)).strip()}]
    return out


def _edgar_name_search(q: str, session: requests.Session) -> List[Dict]:
    url = ("https://www.sec.gov/cgi-bin/browse-edgar?"
           + urllib.parse.urlencode({"company": q, "owner": "include", "action": "getcompany", "count": 100}))
    try:
        return parse_name_results(sec_utils._polite_get(session, url).text)
    except requests.RequestException:
        return []


def search_followable(q: str, session: requests.Session) -> List[Dict]:
    """Companies by ticker/name, tracked funds, then any SEC filer by name (people too)."""
    q = q.strip()
    if len(q) < 2:
        return []
    up = q.upper()
    out: Dict[str, Dict] = {}
    for m in institutional_holdings.MANAGERS:
        if up in m["name"].upper() or up in m["manager"].upper():
            out[m["cik"]] = {"cik": m["cik"], "name": m["name"], "kind": "fund", "ticker": None,
                             "detail": m["manager"]}
    for r in sec_utils.get_ticker_lookup(session):
        if r["ticker"].upper() == up or (len(up) >= 3 and up in r["title"].upper()):
            cik = str(r["cik_str"]).zfill(10)
            out.setdefault(cik, {"cik": cik, "name": r["title"], "kind": "company",
                                 "ticker": r["ticker"].upper(), "detail": r["ticker"].upper()})
        if len(out) >= 8:
            break
    # EDGAR files people LAST FIRST, often under a formal name ("HUANG JEN HSUN"
    # for Jensen Huang), so for a two-word query also search the last name and
    # keep filers whose name also has a word starting like the first name.
    words = q.split()
    candidates = _edgar_name_search(q, session)
    if len(words) >= 2:
        first, last = words[0].upper(), words[-1]
        for r in _edgar_name_search(last, session):
            if any(w.startswith(first[:3]) for w in r["name"].upper().split()):
                candidates.append(r)
    for r in candidates:
        out.setdefault(r["cik"], {**r, "kind": "person", "ticker": None, "detail": "SEC filer"})
    return list(out.values())[:10]


# =============================================================================
# Reading EDGAR
# =============================================================================

_ENTRY = re.compile(r"<entry>(.*?)</entry>", re.S)
_TITLE = re.compile(r"<title>(.*?) - (.*?) \((\d{10})\) \(([^)]+)\)</title>")


def parse_feed(xml_text: str) -> Dict[str, Dict]:
    """
    Pure function. {accession: {form, filed_at, url, parties: [{cik, name, role}]}}.
    The feed has one entry per party, so a filing's entries are merged.
    """
    filings: Dict[str, Dict] = {}
    for e in _ENTRY.findall(xml_text):
        t = _TITLE.search(e)
        acc = re.search(r"accession-number=([\d-]+)", e)
        if not t or not acc:
            continue
        link = re.search(r'href="([^"]+)"', e)
        updated = re.search(r"<updated>([^<]+)<", e)
        f = filings.setdefault(acc.group(1), {
            "accession": acc.group(1), "form": html.unescape(t.group(1)).strip(),
            "filed_at": updated.group(1) if updated else None,
            "url": html.unescape(link.group(1)) if link else None, "parties": [],
        })
        f["parties"].append({"name": html.unescape(t.group(2)), "cik": t.group(3), "role": t.group(4)})
    return filings


def read_feed(session: requests.Session, seen: set) -> Dict[str, Dict]:
    """Newest first, paging back until it reaches filings already seen."""
    out: Dict[str, Dict] = {}
    for page in range(MAX_FEED_PAGES):
        r = sec_utils._polite_get(session, FEED_URL.format(type="", start=page * 100))
        r.raise_for_status()
        batch = parse_feed(r.text)
        out.update(batch)
        if not batch or any(a in seen for a in batch):
            break
    return out


def _seen_set() -> set:
    with db._connect() as conn:
        return {r["accession"] for r in conn.execute("SELECT accession FROM alert_seen")}


def _mark_seen(accessions: List[str]) -> None:
    with db._connect() as conn:
        conn.executemany("INSERT OR IGNORE INTO alert_seen VALUES (?, ?)",
                         [(a, time.time()) for a in accessions])
        conn.execute("DELETE FROM alert_seen WHERE seen_at < ?", (time.time() - 14 * 86400,))


def _filing_meta(cik: str, accession: str, session: requests.Session) -> Optional[Dict]:
    """Primary document, items and report date, from the filer's own list (always fresh)."""
    r = sec_utils._polite_get(session, sec_utils.SUBMISSIONS_URL.format(cik=cik.zfill(10)))
    r.raise_for_status()
    rec = r.json().get("filings", {}).get("recent", {})
    if accession in rec.get("accessionNumber", []):
        i = rec["accessionNumber"].index(accession)
        return {"form": rec["form"][i], "filing_date": rec["filingDate"][i], "report_date": rec["reportDate"][i],
                "accession_number": accession.replace("-", ""), "primary_document": rec["primaryDocument"][i],
                "items": rec["items"][i] or ""}
    return None


def _doc_url(cik: str, meta: Dict, doc: Optional[str] = None) -> str:
    return (f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{meta['accession_number']}/"
            f"{doc or meta['primary_document']}")


def _ticker_for_cik(cik: str, session: requests.Session) -> Optional[str]:
    tickers = aftermath.company_profile(cik.zfill(10), session).get("tickers") or []
    return tickers[0] if tickers else None


# =============================================================================
# Form-specific briefs (each returns headline, importance, points, tickers)
# =============================================================================

def summarize_form4(xml_text: str) -> Dict:
    """Pure function. Who, what they did, how much of their stake, and any stated reason."""
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)

    def text(node, path):
        el = node.find(path)
        return el.text.strip() if el is not None and el.text else ""

    buys = sells = shares_bought = shares_sold = 0.0
    other = set()
    after = None
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = text(tx, "transactionCoding/transactionCode")
        try:
            shares = float(text(tx, "transactionAmounts/transactionShares/value") or 0)
            value = shares * float(text(tx, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            shares = value = 0.0
        if code == "P":
            buys += value
            shares_bought += shares
        elif code == "S":
            sells += value
            shares_sold += shares
        else:
            other.add(code)
        held = text(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
        if held and code in ("P", "S"):
            after = float(held)
    rel = root.find("reportingOwner/reportingOwnerRelationship")
    title = text(rel, "officerTitle") if rel is not None else ""
    is_director = rel is not None and text(rel, "isDirector").lower() in ("1", "true")
    is_owner = rel is not None and text(rel, "isTenPercentOwner").lower() in ("1", "true")
    footnotes = " ".join((f.text or "").strip() for f in root.findall("footnotes/footnote"))
    return {
        "owner": text(root, "reportingOwner/reportingOwnerId/rptOwnerName"),
        "owner_cik": text(root, "reportingOwner/reportingOwnerId/rptOwnerCik"),
        "issuer": text(root, "issuer/issuerName"),
        "issuer_cik": text(root, "issuer/issuerCik"),
        "ticker": text(root, "issuer/issuerTradingSymbol").upper() or None,
        "role": title or ("Director" if is_director else "10% owner" if is_owner else "Insider"),
        "buys": buys, "sells": sells, "shares_bought": shares_bought, "shares_sold": shares_sold,
        "shares_after": after, "other_codes": sorted(other), "footnotes": footnotes,
        "plan": text(root, "aff10b5One").lower() in ("1", "true"),
    }


def stake_change_pct(s: Dict) -> Optional[float]:
    """Pure function. Share of the prior holding sold (or added). None if not reported."""
    traded = s["shares_sold"] or s["shares_bought"]
    if s["shares_after"] is None or not traded:
        return None
    before = s["shares_after"] + s["shares_sold"] - s["shares_bought"]
    return round(traded / before * 100, 1) if before > 0 else None


_REASON_CUES = re.compile(
    r"(?i)\b(?:repurchase\s+(?:agreement|obligation)|share\s+repurchase|10b5-1|trading\s+(?:plan|arrangement)|"
    r"secondary\s+offering|sold\s+to\s+the\s+company|estate\s+planning)\b")


def classify_trade(s: Dict, issuer_sentences: List[str], prior_trades: int) -> Dict:
    """
    Pure function. Why this trade happened, as far as the documents say.
    kind: 'buyback' (the company's own repurchase arrangement), 'plan',
    'tax', 'estate', or 'decision' (no mechanical explanation found).
    """
    notes = s.get("footnotes") or ""
    if any(re.search(r"(?i)repurchase\s+(?:agreement|obligation)|share\s+repurchase", x) for x in issuer_sentences):
        return {"kind": "buyback", "reason": "Sold under an arrangement with the company tied to its share buyback, "
                                             "not a decision about the stock."}
    if s.get("plan") or re.search(r"(?i)10b5-1", notes):
        return {"kind": "plan", "reason": "Made under a pre-set Rule 10b5-1 plan, arranged months in advance."}
    if re.search(r"(?i)withh\w+|tax\s+(?:obligation|liabilit)|cover\s+.{0,20}tax", notes):
        return {"kind": "tax", "reason": "Sold to cover taxes on vested stock, according to the filing's footnotes."}
    if re.search(r"(?i)estate\s+planning|charit|gift", notes):
        return {"kind": "estate", "reason": "Related to estate planning or charitable giving, per the filing's footnotes."}
    if prior_trades >= 3:
        return {"kind": "plan", "reason": f"No reason stated, but this is the {prior_trades + 1}th similar trade in a year, "
                                          "which suggests a routine programme."}
    return {"kind": "decision", "reason": "No plan or arrangement found in the filing or the company's recent reports, "
                                          "so this looks like their own decision. The filing doesn't say why."}


def _issuer_explanations(issuer_cik: str, owner: str, session: requests.Session) -> List[str]:
    """Sentences in the company's latest 10-Q/10-K that name this holder alongside a reason."""
    words = [w for w in re.findall(r"[A-Za-z]+", owner) if w.upper() not in ("INC", "CORP", "LLC", "LP", "CO", "THE")]
    if not words:
        return []
    # Entities read in order ("Berkshire Hathaway"); people are filed LAST FIRST.
    name = re.compile(r"(?i)\b" + re.escape(words[0]) + r"\b")
    f = next((x for x in pit.all_filings(issuer_cik, session) if x["form"] in ("10-Q", "10-K")), None)
    text = (sec_utils.fetch_filing_text(issuer_cik, f, session) or "") if f else ""
    out = [x for x in bottleneck_detector._sentences(text) if name.search(x) and _REASON_CUES.search(x)]
    return out[:3]


def _prior_trades(s: Dict, session: requests.Session) -> List[Dict]:
    """This holder's other trades in this stock over the past year."""
    if not s["owner_cik"]:
        return []
    r = sec_utils._polite_get(session, sec_utils.SUBMISSIONS_URL.format(cik=s["owner_cik"].zfill(10)))
    rec = r.json().get("filings", {}).get("recent", {})
    cutoff = (datetime.now() - timedelta(days=365)).date().isoformat()
    out, checked = [], 0
    for i, form in enumerate(rec.get("form", [])):
        if rec["filingDate"][i] < cutoff or checked >= 40:
            break
        if form != "4":
            continue
        checked += 1
        acc = rec["accessionNumber"][i].replace("-", "")
        cached = db.cache_get("form4_parsed", acc, ttl_seconds=None)
        if cached is None:
            doc = rec["primaryDocument"][i].split("/")[-1]
            url = f"https://www.sec.gov/Archives/edgar/data/{s['owner_cik'].lstrip('0')}/{acc}/{doc}"
            try:
                cached = summarize_form4(sec_utils._polite_get(session, url).text)
            except (requests.RequestException, ET.ParseError):
                continue
            db.cache_set("form4_parsed", acc, cached)
        if cached["ticker"] == s["ticker"] and (cached["sells"] or cached["buys"]):
            out.append({"date": rec["filingDate"][i], "sold": cached["sells"], "bought": cached["buys"]})
    return out[1:] if out else []  # newest entry is this filing


def _brief_form4(cik: str, meta: Dict, follow: Dict, session: requests.Session) -> Dict:
    doc = meta["primary_document"].split("/")[-1]
    r = sec_utils._polite_get(session, _doc_url(cik, meta, doc))
    r.raise_for_status()
    s = summarize_form4(r.text)
    who, stock = f"{s['owner']} ({s['role']})", s["ticker"] or s["issuer"]
    if not s["buys"] and not s["sells"]:
        return {"headline": f"{who}: routine filing on {stock} (awards, tax withholding or similar)",
                "importance": LOW, "tickers": [], "points": ["No open-market buying or selling."],
                "takeaway": {"meaning": "Nothing happened that says anything about the stock.",
                             "if_you_own": "No action suggested by this filing.", "if_watching": "Ignore it."}}

    prior = _prior_trades(s, session)
    sentences = _issuer_explanations(s["issuer_cik"].zfill(10), s["owner"], session) if s["issuer_cik"] else []
    why = classify_trade(s, sentences, len(prior))
    change = stake_change_pct(s)
    points = [why["reason"]]
    points += [f"From {s['issuer']}'s own filing: “{x[:300]}”" for x in sentences[:2]]
    if change is not None:
        verb = "sold" if s["sells"] else "added"
        points.append(f"That's {change}% of their holding {verb}; they now hold {s['shares_after']:,.0f} shares.")
    if prior:
        points.append(f"Similar trades in the past year: {len(prior)} (" + ", ".join(p["date"] for p in prior[:5]) + ").")

    if s["buys"] > 0:
        imp = LOW if why["kind"] == "plan" else HIGH if s["buys"] >= 100_000 else MEDIUM
        avg = s["buys"] / s["shares_bought"] if s["shares_bought"] else None
        return {"headline": f"{who} bought {_usd(s['buys'])} of {stock} on the open market",
                "importance": imp, "tickers": [s["ticker"]] if s["ticker"] else [], "points": points,
                "takeaway": {
                    "meaning": "An insider spent their own money on the stock, the most meaningful kind of insider trade."
                               if why["kind"] != "plan" else "A pre-planned purchase says less than a one-off decision.",
                    "if_you_own": "A mild positive. It doesn't change the business, so keep judging it on your original reasons.",
                    "if_watching": f"They paid about ${avg:,.2f} a share. Compare that with today's price, and look at "
                                   "the case for and against below." if avg else "Look at the case for and against below.",
                }}

    mechanical = why["kind"] in ("buyback", "plan", "tax", "estate")
    small = change is not None and change < 5
    imp = LOW if mechanical or small else HIGH if (change or 0) >= 20 else MEDIUM if s["sells"] >= 1_000_000 else LOW
    brief = {"headline": f"{who} sold {_usd(s['sells'])} of {stock}" + (f" ({change}% of their stake)" if change else ""),
             "direction": None if mechanical else "negative", "importance": imp, "points": points,
             "tickers": [s["ticker"]] if s["ticker"] and imp != LOW else []}
    if mechanical:
        brief["verdict"] = {"label": "No signal", "tone": "neutral", "why": why["reason"]}
        brief["takeaway"] = {"meaning": "This sale isn't an opinion on the stock. It would have happened anyway.",
                             "if_you_own": "This is not a reason to sell.",
                             "if_watching": "No new information here. Don't read it as bearish."}
    elif small:
        brief["verdict"] = {"label": "No signal", "tone": "neutral", "why": f"Only {change}% of their stake."}
        brief["takeaway"] = {"meaning": "A small trim. Insiders sell for personal reasons all the time.",
                             "if_you_own": "Not a reason to act on its own.", "if_watching": "Little information here."}
    else:
        brief["takeaway"] = {"meaning": "A meaningful sale with no plan or arrangement behind it. The filing doesn't say why.",
                             "if_you_own": "Worth rechecking your reasons for owning it, especially if other insiders are selling too.",
                             "if_watching": "A caution flag, not proof of a problem. See the evidence below."}
    return brief


def _brief_13f(cik: str, meta: Dict, follow: Dict, session: requests.Session) -> Dict:
    fresh = [{"accession_number": f["accession_number"], "filing_date": f["filing_date"],
              "report_date": f["report_date"]} for f in _submissions_13f(cik, session)]
    prior = next((f for f in fresh if f["report_date"] < meta["report_date"]), None)
    curr = institutional_holdings.fetch_holdings(cik, meta, session)
    prev = institutional_holdings.fetch_holdings(cik, prior, session) if prior else None
    if curr is None:
        raise RuntimeError("information table not readable yet")
    curr = institutional_holdings.normalize_value_units(curr)
    prev = institutional_holdings.normalize_value_units(prev) if prev else {}
    changes = [c for c in institutional_holdings.compute_changes(prev, curr) if not c["put_call"]]
    tickers = institutional_holdings.map_cusips([c["cusip"] for c in changes[:40]])
    for c in changes:
        c["ticker"] = tickers.get(c["cusip"])

    def line(c):
        return f"{c.get('ticker') or c['name']} ({_usd(abs(c['est_value_change']))}, {c['weight_curr_pct']:.1f}% of portfolio)"

    new = [c for c in changes if c["change_type"] == "new"]
    added = [c for c in changes if c["change_type"] == "added"]
    exited = [c for c in changes if c["change_type"] == "exited"]
    trimmed = [c for c in changes if c["change_type"] == "trimmed"]
    points = [f"Quarter ended {meta['report_date']}: {len(new)} new, {len(added)} added, "
              f"{len(trimmed)} trimmed, {len(exited)} sold out."]
    if new:
        points.append("New positions: " + ", ".join(line(c) for c in new[:5]))
    if added:
        points.append("Biggest adds: " + ", ".join(line(c) for c in added[:4]))
    if exited:
        points.append("Sold out of: " + ", ".join(c.get("ticker") or c["name"] for c in exited[:5]))
    points.append("These are quarter-end holdings filed up to 45 days later, so positions may already have changed.")
    top = [c["ticker"] for c in sorted(new + added, key=lambda c: -c["est_value_change"]) if c.get("ticker")][:3]
    lead = f": top buy {top[0]}" if top else ""
    age = (datetime.now() - datetime.fromisoformat(meta["report_date"])).days
    moved = []
    for t in top:
        p0, p1 = pit.price_on(t, meta["report_date"]), pit.price_on(t, pit.today())
        if p0 and p1:
            moved.append(f"{t} {(p1 / p0 - 1) * 100:+.0f}%")
    return {"headline": f"{follow['name']} filed its 13F: {_count(len(new), 'new position')}, "
                        f"{_count(len(exited), 'exit')}{lead}",
            "importance": HIGH, "points": points, "tickers": top,
            "takeaway": {
                "meaning": f"This shows what they held {age} days ago. They may have traded since.",
                "if_you_own": "If they exited something you own, find out why before reacting. Funds sell for many reasons, "
                              "including needing cash.",
                "if_watching": ("Since that date: " + ", ".join(moved) + ". " if moved else "")
                               + "A big position (over 5% of the portfolio) signals more conviction than a small one.",
            }}


def _submissions_13f(cik: str, session: requests.Session) -> List[Dict]:
    r = sec_utils._polite_get(session, sec_utils.SUBMISSIONS_URL.format(cik=cik.zfill(10)))
    r.raise_for_status()
    rec = r.json().get("filings", {}).get("recent", {})
    return [{"accession_number": rec["accessionNumber"][i].replace("-", ""), "filing_date": rec["filingDate"][i],
             "report_date": rec["reportDate"][i]}
            for i, f in enumerate(rec.get("form", [])) if f == "13F-HR"]


def _brief_8k(cik: str, meta: Dict, follow: Dict, session: requests.Session) -> Dict:
    items = [i for i in meta["items"].split(",") if i]
    said = [ITEM_LABELS[i] for i in items if i in ITEM_LABELS]
    text = sec_utils.fetch_filing_text(cik, meta, session) or ""
    points = [f"It {', '.join(said[:-1]) + ' and ' + said[-1] if len(said) > 1 else said[0]}."] if said else []
    ticker = _ticker_for_cik(cik, session)
    imp, headline = LOW, f"{follow['name']} filed an 8-K" + (f": {said[0]}" if said else "")
    deal = deal_monitor.classify_item_101(text) if "1.01" in items else None
    if deal:
        points.append(f"“{deal['evidence']}”")
        if deal["deal_type"] in ("commercial", "m_and_a"):
            kind = "a commercial agreement" if deal["deal_type"] == "commercial" else "a merger or acquisition deal"
            imp, headline = HIGH, f"{follow['name']} disclosed {kind}"
        else:
            headline = f"{follow['name']} disclosed a financing agreement"
    if "2.02" in items:
        imp, headline = max_imp(imp, MEDIUM), f"{follow['name']} reported earnings"
    if "4.02" in items or "2.06" in items:
        imp, headline = HIGH, f"{follow['name']}: {said[0] if said else 'material negative event'}"
    if "5.02" in items:
        imp = max_imp(imp, MEDIUM)
    takeaway = {"meaning": "A signed agreement or acquisition can change the business." if imp == HIGH else
                "Financing or housekeeping: usually no change to the investment case.",
                "if_you_own": "Read the agreement summary and judge how much it changes revenue or risk."
                if imp == HIGH else "Usually no action needed, unless the debt or share count is large for the company.",
                "if_watching": "Check whether the price has already moved on the news."
                if imp == HIGH else "Nothing here to act on."}
    if "2.02" in items:
        takeaway = {"meaning": "Results are out. Milestone doesn't extract earnings figures yet, so read the release.",
                    "if_you_own": "Compare revenue, margins and guidance with what you expected.",
                    "if_watching": "See how the stock reacted before acting: big moves after earnings often continue or reverse."}
    return {"headline": headline, "importance": imp, "points": points, "tickers": [ticker] if ticker else [],
            "takeaway": takeaway}


def max_imp(a: str, b: str) -> str:
    return a if _ORDER[a] <= _ORDER[b] else b


def _brief_periodic(cik: str, meta: Dict, follow: Dict, session: requests.Session) -> Dict:
    text = sec_utils.fetch_filing_text(cik, meta, session) or ""
    tight = bottleneck_detector.scan_own_filing(text, meta["form"])
    signals = bottleneck_detector.scan_filing_text(text)
    points = []
    if tight["mentions"]:
        points.append(f"Its MD&A describes tight supply or pricing power ({tight['mentions']} passages): "
                      f"“{tight['evidence'][0][:260]}”")
    for s in signals[:3]:
        points.append(f"Bottleneck language, {s['category']}: “{s['evidence'][:220]}”")
    if not points:
        points.append("No supply-bottleneck or pricing-power language detected.")
    ticker = _ticker_for_cik(cik, session)
    # What changed since its previous report of the same type is the news, not the level.
    prev = next((f for f in pit.all_filings(cik, session)
                 if f["form"] == meta["form"] and f["filing_date"] < meta["filing_date"]), None)
    before = None
    if prev:
        old = sec_utils.fetch_filing_text(cik, prev, session)
        before = bottleneck_detector.scan_own_filing(old, prev["form"])["mentions"] if old else None
    delta = (f"Scarcity passages: {tight['mentions']} now vs {before} in its previous {meta['form']}."
             if before is not None else f"Scarcity passages: {tight['mentions']}.")
    points.insert(0, delta)
    rising = before is not None and tight["mentions"] > before
    return {"headline": f"{follow['name']} filed its {meta['form']}"
                        + (": scarcity language rising" if rising else ""),
            "importance": HIGH if rising and tight["mentions"] >= 2 else MEDIUM if rising else LOW, "points": points,
            "tickers": [ticker] if ticker else [],
            "takeaway": {"meaning": "More talk of tight supply than last time, which can come before pricing power."
                         if rising else "No increase in scarcity language compared with its last report.",
                         "if_you_own": "Check that the growth you own it for is still showing up.",
                         "if_watching": "Worth a closer look." if rising else "Nothing new here on bottlenecks."}}


def _brief_stake(filing: Dict, follow: Dict, session: requests.Session) -> Dict:
    subject = next((p for p in filing["parties"] if p["role"].lower().startswith("subject")), None)
    filer = next((p for p in filing["parties"] if p["role"].lower().startswith("filed")), None)
    active = "13D" in filing["form"]
    amended = filing["form"].endswith("/A")
    ticker = _ticker_for_cik(subject["cik"], session) if subject else None
    what = "changed its" if amended else "reported a"
    head = (f"{filer['name'] if filer else follow['name']} {what} stake of over 5% in "
            f"{subject['name'] if subject else 'a company'}")
    return {"headline": head, "importance": HIGH if active else MEDIUM, "tickers": [ticker] if ticker else [],
            "points": ["Schedule 13D means the holder may seek to influence the company (activist)." if active
                       else "Schedule 13G is a passive stake of over 5%."]}


def analyze_filing(filing: Dict, follow: Dict, session: requests.Session) -> Dict:
    form = filing["form"]
    if form.startswith(("SC 13", "SCHEDULE 13")):
        return _brief_stake(filing, follow, session)
    cik = follow["cik"]
    meta = _filing_meta(cik, filing["accession"], session)
    if meta is None:
        raise RuntimeError("filing not in the filer's list yet")
    if form in ("4", "4/A"):
        return _brief_form4(cik, meta, follow, session)
    if form.startswith("13F"):
        return _brief_13f(cik, meta, follow, session)
    if form.startswith("8-K"):
        return _brief_8k(cik, meta, follow, session)
    if form in ("10-K", "10-Q", "10-K/A"):
        return _brief_periodic(cik, meta, follow, session)
    if form == "144":
        return {"headline": f"{follow['name']}: proposed insider sale (Form 144)", "importance": LOW,
                "tickers": [], "points": ["Notice that an insider intends to sell. Often pre-planned."]}
    if form in ("S-1", "S-1/A", "424B4", "F-1"):
        return {"headline": f"{follow['name']} filed an offering document ({form})", "importance": MEDIUM,
                "tickers": [], "points": ["Registers securities for sale, as in an IPO or follow-on offering."]}
    return {"headline": f"{follow['name']} filed a {form}", "importance": LOW, "tickers": [], "points": []}


def scan_deal_8k(filing: Dict, filer: Dict, follows: List[Dict], session: requests.Session) -> List[Dict]:
    """
    A company with no link to you filed an 8-K: does it name someone you
    follow as investor or counterparty? Reads the deal items, then any
    press-release exhibits. Returns [{follow, brief}].
    """
    meta = _filing_meta(filer["cik"], filing["accession"], session)
    if meta is None:
        raise RuntimeError("filing not in the filer's list yet")
    if not DEAL_ITEMS & set(meta["items"].split(",")):
        return []
    r = sec_utils._polite_get(session, _doc_url(filer["cik"], meta))
    r.raise_for_status()
    texts = [aftermath._item_sections(sec_utils.html_to_text(r.text))]
    try:
        idx = sec_utils._polite_get(session, _doc_url(filer["cik"], meta, "index.json")).json()
        for it in idx.get("directory", {}).get("item", []):
            n = it.get("name", "").lower()
            if re.search(r"ex[-_]?99", n) and n.endswith((".htm", ".html")):
                x = sec_utils._polite_get(session, _doc_url(filer["cik"], meta, it["name"]))
                texts.append(re.sub(r"\s+", " ", sec_utils.html_to_text(x.text))[:8000])
    except (requests.RequestException, ValueError):
        pass
    joined = " ".join(texts)
    ticker = _ticker_for_cik(filer["cik"], session)
    out = []
    for f in follows:
        if not f["aliases"] or f["cik"].lstrip("0") == filer["cik"].lstrip("0"):
            continue
        hit = aftermath.classify_counterparty(joined, f["aliases"])
        if not hit:
            continue
        amt = aftermath.extract_amount(joined, f["aliases"])
        size = f" ({_usd(amt['amount_usd'])} stated)" if amt else ""
        verb = "invested in" if hit["relationship"] == "invested" else "has a deal with"
        out.append({"follow": f, "brief": {
            "headline": f"{f['name']} {verb} {filer['name']}{size}",
            "importance": HIGH if hit["relationship"] == "invested" else MEDIUM,
            "points": [f"“{hit['evidence']}”", f"Disclosed by {filer['name']}, not by {f['name']}, whose own filings may never mention it."]
            + ([f"Amount from: “{amt['amount_sentence'][:240]}”"] if amt else []),
            "tickers": [ticker] if ticker else [],
            "takeaway": {"meaning": f"{f['name']} putting money in is a real vote of confidence." if hit["relationship"] == "invested"
                         else "A partnership announcement. On their own these often fade, especially at small companies.",
                         "if_you_own": "Judge how much this changes the business, not just the headline.",
                         "if_watching": "In our history, investments held up better than announced agreements. "
                                        "Check whether the price has already jumped."},
        }})
    return out


# =============================================================================
# Research on the companies involved: "the info I need, if any"
# =============================================================================

def research_ticker(ticker: str, session: requests.Session) -> Optional[Dict]:
    p = company_profile.build_profile(ticker, session)
    if p.get("error"):
        return None
    return {
        "ticker": ticker, "name": p.get("name"), "industry": p.get("industry"),
        "does": ((p.get("description") or {}).get("summary") or "")[:280],
        "price": (p.get("stock") or {}).get("price"), "return_1y_pct": (p.get("stock") or {}).get("return_1y_pct"),
        "score": p["score"]["score"], "case_for": p["case"]["for"], "case_against": p["case"]["against"],
    }


def verdict(importance: str, research: List[Dict], direction: Optional[str] = None) -> Dict:
    """
    Pure function. A plain read of whether this deserves your time, from the
    balance of evidence for and against. It deliberately never says buy, and
    doesn't lean on the buy score: that score hasn't proven predictive.
    """
    if importance == LOW:
        return {"label": "Nothing actionable", "tone": "neutral", "why": "Routine filing."}
    if not research:
        return {"label": "Read it yourself", "tone": "neutral",
                "why": "No public company with enough data to assess."}
    best = max(research, key=lambda r: len(r["case_for"]) - len(r["case_against"]))
    pros, cons = len(best["case_for"]), len(best["case_against"])
    tally = f"{best['ticker']}: {pros} point{'' if pros == 1 else 's'} for, {cons} against."
    if pros - cons >= 2:
        # A big holder selling isn't a green light, whatever the company's general evidence says.
        if direction == "negative":
            return {"label": "Mixed evidence", "tone": "warn", "why": f"A sale, despite positive evidence. {tally}"}
        return {"label": "Worth researching", "tone": "good", "why": tally}
    if cons - pros >= 2:
        return {"label": "Be careful", "tone": "bad", "why": tally}
    return {"label": "Mixed evidence", "tone": "warn", "why": tally}


# =============================================================================
# Storing and delivering
# =============================================================================

def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _usd(v: float) -> str:
    a = abs(v)
    return f"${a / 1e9:,.2f}B" if a >= 1e9 else f"${a / 1e6:,.1f}M" if a >= 1e6 else f"${a:,.0f}"


def _create(filing: Dict, follow: Dict, match_type: str, filer_name: str) -> Optional[int]:
    with db._connect() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO alerts (accession, follow_cik, follow_name, form, filer_name, filing_url,
               filed_at, detected_at, match_type, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'analyzing')""",
            (filing["accession"], follow["cik"], follow["name"], filing["form"], filer_name, filing.get("url"),
             filing.get("filed_at"), time.time(), match_type))
        return cur.lastrowid if cur.rowcount else None


def _finish(alert_id: int, brief: Dict, status: str = "ready") -> None:
    with db._connect() as conn:
        conn.execute("UPDATE alerts SET status = ?, importance = ?, headline = ?, brief = ? WHERE id = ?",
                     (status, brief["importance"], brief["headline"], json.dumps(brief), alert_id))


def get_alert(alert_id: int) -> Optional[Dict]:
    with db._connect() as conn:
        r = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    return _row(r) if r else None


def _row(r) -> Dict:
    d = dict(r)
    d["brief"] = json.loads(d["brief"]) if d.get("brief") else None
    return d


def list_alerts(limit: int = 100, importance: Optional[str] = None) -> List[Dict]:
    sql, args = "SELECT * FROM alerts", []
    if importance:
        sql += " WHERE importance = ?"
        args.append(importance)
    with db._connect() as conn:
        rows = [_row(r) for r in conn.execute(sql + " ORDER BY detected_at DESC LIMIT ?", (*args, limit))]
    for a in rows:  # how each company has moved since the alert
        for r in (a["brief"] or {}).get("research", []):
            if r.get("price_at_alert"):
                now = pit.price_on(r["ticker"], pit.today())
                r["since_alert_pct"] = round((now / r["price_at_alert"] - 1) * 100, 1) if now else None
    return rows


def unread_count() -> Dict:
    with db._connect() as conn:
        n = conn.execute("""SELECT COUNT(*) c FROM alerts WHERE is_read = 0 AND status = 'ready'
                            AND importance IN ('high','medium')""").fetchone()["c"]
    return {"unread": n}


def mark_read(alert_id: Optional[int] = None) -> None:
    with db._connect() as conn:
        if alert_id:
            conn.execute("UPDATE alerts SET is_read = 1 WHERE id = ?", (alert_id,))
        else:
            conn.execute("UPDATE alerts SET is_read = 1")


def _xml(s: str) -> str:
    return html.escape(s, quote=True).replace("'", "&apos;")


def windows_toast(title: str, body: str, url: str) -> bool:
    """A Windows notification from WSL; clicking it opens the alert."""
    xml = (f'<toast activationType="protocol" launch="{_xml(url)}"><visual><binding template="ToastGeneric">'
           f"<text>{_xml(title)}</text><text>{_xml(body)}</text></binding></visual></toast>")
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        "$x.LoadXml([Console]::In.ReadToEnd());"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)"
    )
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           input=xml.encode("utf-8"), capture_output=True, timeout=30)
        return p.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def send_email(subject: str, body: str) -> bool:
    """Optional: set ALERT_EMAIL_TO, SMTP_HOST, SMTP_USER, SMTP_PASSWORD (and SMTP_PORT)."""
    to, host = os.environ.get("ALERT_EMAIL_TO"), os.environ.get("SMTP_HOST")
    if not to or not host:
        return False
    msg = EmailMessage()
    user = os.environ.get("SMTP_USER", to)
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            if os.environ.get("SMTP_PASSWORD"):
                s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException):
        return False


def deliver(alert: Dict) -> None:
    if alert["importance"] not in (HIGH, MEDIUM):
        return
    brief = alert["brief"]
    label = (brief.get("verdict") or {}).get("label", "")
    url = f"http://127.0.0.1:8000/app/alerts/{alert['id']}"
    windows_toast(alert["headline"][:120], f"{label} · {alert['form']}. Click for the brief.", url)
    send_email(f"[{label}] {alert['headline']}", "\n\n".join(
        [alert["headline"], *brief.get("points", []), f"Full brief: {url}", f"Filing: {alert.get('filing_url')}"]))
    with db._connect() as conn:
        conn.execute("UPDATE alerts SET notified_at = ? WHERE id = ?", (time.time(), alert["id"]))


# =============================================================================
# The monitor
# =============================================================================

# Separate pools: reading every 8-K in the market must never delay a filing
# by someone you actually follow.
_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="alert")
_scan_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="alert-8k")
_state = {"running": False, "last_poll": None, "last_error": None, "polls": 0, "filings_seen": 0,
          "scanned_8ks": 0, "poll_seconds": POLL_SECONDS}
RETRY_DELAYS = (45, 120, 300, 900)  # a new filing can take a moment to appear everywhere


def _complete(alert_id: int, brief: Dict, session: requests.Session) -> None:
    research = []
    if brief["importance"] != LOW:
        companies = set()  # GOOGL and GOOG are one company
        for t in [x for x in brief.get("tickers", []) if x]:
            cik = sec_utils.get_cik_for_ticker(t, session)
            if cik in companies or len(companies) >= 3:
                continue
            companies.add(cik)
            try:
                r = research_ticker(t, session)
                if r:
                    r["price_at_alert"] = r.get("price")
                    research.append(r)
            except Exception:
                continue
    brief["research"] = research
    brief.setdefault("verdict", verdict(brief["importance"], research, brief.get("direction")))
    _finish(alert_id, brief)
    deliver(get_alert(alert_id))


def _process(alert_id: int, filing: Dict, follow: Dict) -> None:
    session = sec_utils.make_sec_session()
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            _complete(alert_id, analyze_filing(filing, follow, session), session)
            return
        except Exception as e:
            if attempt == len(RETRY_DELAYS):
                # Still tell the person: a filing they follow landed, even if unread.
                _finish(alert_id, {"headline": f"{follow['name']} filed a {filing['form']}", "importance": MEDIUM,
                                   "points": [f"Couldn't read it automatically ({type(e).__name__}). Open the filing."],
                                   "tickers": [], "research": [],
                                   "verdict": {"label": "Read it yourself", "tone": "neutral", "why": "Automatic analysis failed."}},
                        status="ready")
                deliver(get_alert(alert_id))
                return
            time.sleep(RETRY_DELAYS[attempt])


def _process_8k_scan(filing: Dict, filer: Dict, follows: List[Dict]) -> None:
    session = sec_utils.make_sec_session()
    for delay in (0, *RETRY_DELAYS):
        time.sleep(delay)
        try:
            for hit in scan_deal_8k(filing, filer, follows, session):
                aid = _create(filing, hit["follow"], "named_in_8k", filer["name"])
                if aid:
                    _complete(aid, hit["brief"], session)
            return
        except Exception:
            continue


def handle_filings(filings: Dict[str, Dict], follows: List[Dict]) -> None:
    by_cik = {f["cik"]: f for f in follows}
    for acc, filing in filings.items():
        matched = False
        for party in filing["parties"]:
            f = by_cik.get(party["cik"])
            if not f or filing["form"] not in FORMS:
                continue
            matched = True
            aid = _create(filing, f, "direct", party["name"])
            if aid:
                _executor.submit(_process, aid, filing, f)
        if filing["form"] in ("8-K", "8-K/A") and not matched:
            filer = filing["parties"][0]
            _state["scanned_8ks"] += 1
            _scan_executor.submit(_process_8k_scan, filing, filer, follows)


def poll_once(session: requests.Session) -> int:
    seen = _seen_set()
    filings = read_feed(session, seen)
    new = {a: f for a, f in filings.items() if a not in seen}
    if new:
        # The very first poll only sets the baseline, or a fresh install
        # would alert on hours of old filings.
        if _state["polls"] or seen:
            handle_filings(new, list_follows())
        _mark_seen(list(new))
    _state["polls"] += 1
    _state["filings_seen"] += len(new)
    _state["last_poll"] = time.time()
    db.cache_set("alerts_monitor", "last_poll", time.time())
    return len(new)


def catch_up(session: requests.Session) -> int:
    """After downtime: filings by follows since the last poll, from each one's own list."""
    last = db.cache_get("alerts_monitor", "last_poll", ttl_seconds=None)
    if not last:
        return 0
    since = (datetime.fromtimestamp(last) - timedelta(days=1)).date().isoformat()
    filings: Dict[str, Dict] = {}
    follows = list_follows()
    for f in follows:
        try:
            r = sec_utils._polite_get(session, sec_utils.SUBMISSIONS_URL.format(cik=f["cik"]))
            rec = r.json().get("filings", {}).get("recent", {})
        except (requests.RequestException, ValueError):
            continue
        for i, form in enumerate(rec.get("form", [])):
            if rec["filingDate"][i] < since:
                break
            acc = rec["accessionNumber"][i]
            if form in FORMS:
                x = filings.setdefault(acc, {
                    "accession": acc, "form": form, "filed_at": rec["acceptanceDateTime"][i], "parties": [],
                    "url": f"https://www.sec.gov/Archives/edgar/data/{f['cik'].lstrip('0')}/{acc.replace('-', '')}/{acc}-index.htm"})
                x["parties"].append({"name": f["name"], "cik": f["cik"], "role": "Filer"})
    with db._connect() as conn:
        done = {r["accession"] for r in conn.execute("SELECT DISTINCT accession FROM alerts")}
    done |= _seen_set()
    missed = {a: x for a, x in filings.items() if a not in done}
    handle_filings(missed, follows)
    _mark_seen(list(missed))
    return len(missed)


def _loop() -> None:
    session = sec_utils.make_sec_session()
    _state["running"] = True
    try:
        seed_defaults(session)
        catch_up(session)
    except Exception:
        _state["last_error"] = traceback.format_exc(limit=1)
    while True:
        try:
            poll_once(session)
            _state["last_error"] = None
        except Exception as e:
            _state["last_error"] = f"{type(e).__name__}: {e}"
        time.sleep(POLL_SECONDS)


def start_monitor() -> None:
    threading.Thread(target=_loop, daemon=True, name="alert-monitor").start()


def monitor_status() -> Dict:
    return {**_state, "follows": len(list_follows()),
            "email_configured": bool(os.environ.get("ALERT_EMAIL_TO") and os.environ.get("SMTP_HOST"))}
