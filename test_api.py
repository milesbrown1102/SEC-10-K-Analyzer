# test_api.py
"""
API-level tests through FastAPI's TestClient: security headers, cross-site
write protection, input validation and basic endpoint health. Offline: the
monitor and scheduler are disabled and the database is a temporary file.
Run with: python test_api.py
"""

import os
import tempfile
from pathlib import Path

os.environ["SEC_ANALYZER_MONITOR"] = "off"
os.environ["SEC_ANALYZER_SCHEDULER"] = "off"

import backend.db as db  # noqa: E402

db.DB_PATH = Path(tempfile.mktemp(suffix=".db"))
db.init_db()

from fastapi.testclient import TestClient  # noqa: E402

from backend import alerts, security  # noqa: E402
from backend.main import app  # noqa: E402

alerts._init_tables()
client = TestClient(app)
EVIL = {"Origin": "https://evil.example"}
OWN = {"Origin": "http://127.0.0.1:8000"}


def test_other_sites_cannot_read_responses():
    r = client.get("/follows", headers=EVIL)
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers, r.headers
    r = client.get("/follows", headers=OWN)
    assert r.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"
    print("PASS test_other_sites_cannot_read_responses")


def test_cross_site_writes_refused():
    for headers in (EVIL, {"Sec-Fetch-Site": "cross-site"}):
        r = client.post("/alerts/read", json={}, headers=headers)
        assert r.status_code == 403, (headers, r.status_code)
    assert client.post("/alerts/read", json={}, headers=OWN).status_code == 200
    assert client.post("/alerts/read", json={}).status_code == 200  # scripts / curl: no browser headers
    print("PASS test_cross_site_writes_refused")


def test_guard_logic():
    allowed = security.DEFAULT_ORIGINS
    assert not security.is_forbidden("GET", "https://evil.example", "cross-site", allowed)
    assert security.is_forbidden("POST", "https://evil.example", "", allowed)
    assert security.is_forbidden("DELETE", "", "cross-site", allowed)
    assert not security.is_forbidden("POST", "http://localhost:5173/", "same-site", allowed)
    print("PASS test_guard_logic")


def test_invalid_input_is_422_not_500():
    cases = [
        ("get", "/historical/NVDA/aftermath?filing_date=notadate", None),
        ("get", "/prices/NVDA?years=100000", None),
        ("get", "/prices/%27%3B--?years=1", None),
        ("get", "/alerts?limit=0", None),
        ("get", "/alerts?importance=urgent", None),
        ("get", "/insiders/clusters?days=0", None),
        ("post", "/follows", {"cik": "x", "name": "a", "kind": "company"}),
        ("post", "/follows", {"cik": "123", "name": "a", "kind": "admin"}),
        ("post", "/follows", {"cik": "123", "name": "", "kind": "person"}),
        ("post", "/historical/run", {"ticker": "NVDA", "max_years": 999}),
        ("post", "/universe", {"ticker": "BAD TICKER!"}),
        ("delete", "/follows/abc", None),
    ]
    for method, path, body in cases:
        r = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        assert r.status_code == 422, (method, path, r.status_code, r.text[:200])
    print(f"PASS test_invalid_input_is_422_not_500 ({len(cases)} cases)")


def test_valid_follow_round_trip():
    r = client.post("/follows", json={"cik": "1197649", "name": "Huang Jen Hsun", "kind": "person"})
    assert r.status_code == 200 and any(f["cik"] == "0001197649" for f in r.json())
    r = client.delete("/follows/1197649")
    assert r.status_code == 200 and not any(f["cik"] == "0001197649" for f in r.json())
    print("PASS test_valid_follow_round_trip")


def test_basic_endpoints_respond():
    for path in ("/health", "/alerts", "/alerts/unread", "/alerts/status", "/follows",
                 "/insiders/status", "/schedule"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    print("PASS test_basic_endpoints_respond")


def test_freshness_rules():
    from datetime import date
    from backend import freshness, insider_trading
    assert freshness.thirteen_f_status("2026-06-30", date(2026, 12, 30))["stale"] is True
    assert freshness.thirteen_f_status("2026-09-30", date(2026, 12, 30))["stale"] is False
    assert freshness.thirteen_f_status("2026-09-30", date(2026, 11, 10))["stale"] is False
    original = insider_trading.bulk_covers_through
    insider_trading.bulk_covers_through = lambda: "2026-09-30"
    try:
        w = freshness.insider_window(90, date(2026, 12, 30))
        assert w["as_of"] == "2026-09-30" and w["note"], w  # anchored to the data, and says so
        w = freshness.insider_window(90, date(2026, 10, 3))
        assert w["as_of"] == "2026-10-03" and w["note"] is None, w
    finally:
        insider_trading.bulk_covers_through = original
    r = client.get("/freshness")
    assert r.status_code == 200 and {d["dataset"] for d in r.json()} >= {"Fund holdings (13F)", "Bottleneck scan"}
    print("PASS test_freshness_rules")


if __name__ == "__main__":
    test_other_sites_cannot_read_responses()
    test_cross_site_writes_refused()
    test_guard_logic()
    test_invalid_input_is_422_not_500()
    test_valid_follow_round_trip()
    test_basic_endpoints_respond()
    test_freshness_rules()
    print("\nAll API tests passed.")
