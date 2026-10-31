# test_alerts.py
"""
Offline tests for backend/alerts.py — feed parsing, form briefs, verdicts,
matching. No SEC calls. Run with: python test_alerts.py
"""

import tempfile
from pathlib import Path

import backend.db as db

db.DB_PATH = Path(tempfile.mktemp(suffix=".db"))
db.init_db()

from backend import alerts as al  # noqa: E402

al._init_tables()  # the import-time init ran against the real DB path

FEED = """<feed>
<entry>
<title>4 - Huang Jen Hsun (0001197649) (Reporting)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1197649/000119764926000012/0001197649-26-000012-index.htm"/>
<updated>2026-10-30T16:05:01-04:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001197649-26-000012</id>
</entry>
<entry>
<title>4 - NVIDIA CORP (0001045810) (Issuer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/x"/>
<updated>2026-10-30T16:05:01-04:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001197649-26-000012</id>
</entry>
<entry>
<title>SCHEDULE 13D/A - AT&amp;T INC (0000732717) (Subject)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/y"/>
<updated>2026-10-30T16:06:00-04:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0000000001-26-000001</id>
</entry>
</feed>"""


def test_feed_merges_parties_of_one_filing():
    f = al.parse_feed(FEED)
    assert set(f) == {"0001197649-26-000012", "0000000001-26-000001"}, f
    form4 = f["0001197649-26-000012"]
    assert form4["form"] == "4" and {p["role"] for p in form4["parties"]} == {"Reporting", "Issuer"}
    assert f["0000000001-26-000001"]["form"] == "SCHEDULE 13D/A"
    assert f["0000000001-26-000001"]["parties"][0]["name"] == "AT&T INC"
    print("PASS test_feed_merges_parties_of_one_filing")


def _form4(code, shares=1000, price=100, plan="0", ad="A"):
    return f"""<ownershipDocument>
  <issuer><issuerName>NVIDIA</issuerName><issuerTradingSymbol>nvda</issuerTradingSymbol></issuer>
  <reportingOwner><reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>CFO</officerTitle></reportingOwnerRelationship></reportingOwner>
  <aff10b5One>{plan}</aff10b5One>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
    <transactionAmounts><transactionShares><value>{shares}</value></transactionShares>
      <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
      <transactionAcquiredDisposedCode><value>{ad}</value></transactionAcquiredDisposedCode></transactionAmounts>
  </nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""


def test_form4_separates_buys_sales_and_routine():
    s = al.summarize_form4(_form4("P"))
    assert s["buys"] == 100000 and s["sells"] == 0 and s["ticker"] == "NVDA" and s["role"] == "CFO", s
    assert al.summarize_form4(_form4("S", ad="D"))["sells"] == 100000
    routine = al.summarize_form4(_form4("A", price=0))
    assert routine["buys"] == routine["sells"] == 0 and routine["other_codes"] == ["A"], routine
    print("PASS test_form4_separates_buys_sales_and_routine")


def test_trade_classification_finds_the_reason():
    base = {"plan": False, "footnotes": ""}
    buyback = al.classify_trade(base, ["Pursuant to the share repurchase agreement with Berkshire..."], 0)
    assert buyback["kind"] == "buyback", buyback
    assert al.classify_trade({**base, "plan": True}, [], 0)["kind"] == "plan"
    assert al.classify_trade({**base, "footnotes": "shares withheld to cover tax obligations"}, [], 0)["kind"] == "tax"
    assert al.classify_trade(base, [], 5)["kind"] == "plan"  # repeated trades look routine
    assert al.classify_trade(base, [], 0)["kind"] == "decision"
    print("PASS test_trade_classification_finds_the_reason")


def test_stake_change():
    assert al.stake_change_pct({"shares_sold": 382563.0, "shares_bought": 0.0, "shares_after": 28314666.0}) == 1.3
    assert al.stake_change_pct({"shares_sold": 100.0, "shares_bought": 0.0, "shares_after": None}) is None
    print("PASS test_stake_change")


def test_verdict_only_ever_says_look_closer():
    good = {"ticker": "X", "score": 10, "case_for": [1, 2, 3], "case_against": [1]}
    bad = {"ticker": "Y", "score": 90, "case_for": [1], "case_against": [1, 2, 3]}
    mid = {"ticker": "Z", "score": 45, "case_for": [1, 2], "case_against": [1, 2]}
    assert al.verdict(al.HIGH, [good])["label"] == "Worth researching"
    assert al.verdict(al.HIGH, [bad])["label"] == "Be careful"
    assert al.verdict(al.HIGH, [mid])["label"] == "Mixed evidence"
    assert al.verdict(al.HIGH, [good], "negative")["label"] == "Mixed evidence"  # a sale is never a green light
    assert al.verdict(al.LOW, [])["label"] == "Nothing actionable"
    assert al.verdict(al.HIGH, [])["label"] == "Read it yourself"
    assert al.verdict(al.HIGH, [good])["why"] == "X: 3 points for, 1 against."
    print("PASS test_verdict_only_ever_says_look_closer")


def test_matching_by_cik_and_no_duplicates():
    al.add_follow("1197649", "Jensen Huang", "person")
    submitted = []
    original = al._executor.submit
    al._executor.submit = lambda fn, *a: submitted.append(a)
    try:
        follows = al.list_follows()
        filings = al.parse_feed(FEED)
        al.handle_filings(filings, follows)
        al.handle_filings(filings, follows)  # seen twice: still one alert
    finally:
        al._executor.submit = original
    assert len(submitted) == 1, submitted
    assert submitted[0][2]["name"] == "Jensen Huang"
    print("PASS test_matching_by_cik_and_no_duplicates")


def test_low_importance_never_notifies():
    calls = []
    original = al.windows_toast
    al.windows_toast = lambda *a: calls.append(a) or True
    try:
        al.deliver({"id": 1, "importance": al.LOW, "brief": {}, "headline": "x", "form": "4"})
        assert not calls
        al.deliver({"id": 1, "importance": al.HIGH, "brief": {"verdict": {"label": "Mixed"}, "points": []},
                    "headline": "x", "form": "8-K", "filing_url": None})
        assert len(calls) == 1
    finally:
        al.windows_toast = original
    print("PASS test_low_importance_never_notifies")


def test_name_results_parsing():
    page = ('<td><a href="/cgi-bin/browse-edgar?action=getcompany&CIK=0001197649&owner=include">0001197649</a></td>'
            '<td scope="row">HUANG JEN HSUN</td>')
    assert al.parse_name_results(page) == [{"cik": "0001197649", "name": "HUANG JEN HSUN"}]
    print("PASS test_name_results_parsing")


if __name__ == "__main__":
    test_feed_merges_parties_of_one_filing()
    test_form4_separates_buys_sales_and_routine()
    test_trade_classification_finds_the_reason()
    test_stake_change()
    test_verdict_only_ever_says_look_closer()
    test_matching_by_cik_and_no_duplicates()
    test_low_importance_never_notifies()
    test_name_results_parsing()
    print("\nAll alert tests passed.")
