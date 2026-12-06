import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from weekly_session_coverage import expected_nyse_sessions, weekly_session_coverage
from build_dashboard import snapshot_commentary


def _day(value):
    return date.fromisoformat(value)


def _pairs(ticker, values):
    dates = [_day(s) for s in values.split()]
    return [{"ticker": ticker, "prior_date": start, "flow_date": end} for start, end in zip(dates, dates[1:])]


def test_friday_endpoint_does_not_prove_full_start_or_internal_coverage():
    a = "2026-11-27 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04"
    b = "2026-11-27 2026-11-30 2026-12-01 2026-12-03 2026-12-04"
    c = "2026-12-03 2026-12-04"
    eligible = _pairs("AAA", a) + _pairs("BBB", b) + _pairs("CCC", c)
    excluded = _pairs("DDD", "2026-11-20 2026-12-01")
    ws, we = _day("2026-11-30"), _day("2026-12-04")

    checks = weekly_session_coverage(eligible, excluded, ws, we)
    assert checks["status"] == "partial"
    assert checks["expected_starting_close"] == _day("2026-11-27")
    assert len(checks["expected_flow_dates"]) == 5
    assert checks["full_session_n_funds"] == 1
    assert checks["ending_lag_tickers"] == []
    assert checks["late_start_tickers"] == ["CCC"]
    assert checks["internal_gap_tickers"] == ["BBB"]
    assert checks["excluded_catchup_tickers"] == ["DDD"]

    funds = [{"ticker": t, "to_date": str(we), "flow_usd": i} for i, t in enumerate(("AAA", "BBB", "CCC"), 1)]
    w = {"week_start": str(ws), "week_end": str(we), "total": 6, "rates": 2, "credit": 1,
         "mixed_other": 3, "n_funds": 3, "session_coverage": checks}
    snap = {
        "generated_at": "example", "coverage": {"total_covered_today": 3, "total_expected": 4,
                                                "total_covered": 4, "by_issuer": {}},
        "flows": {"latest_week": {"by_fund": funds}, "weekly": [w], "missing": [],
                  "sleeves_recent": {"start": w["week_start"], "by_sleeve": [{"flow_usd": 6}]}},
    }
    text = snapshot_commentary(snap)["text"]
    assert "partial week ending 2026-12-04" in text
    assert "1 of 3 included funds" in text
    assert "1 started after the prior-week close" in text and "1 missed an internal session" in text
    assert "Excluded catch-up intervals for 1 fund(s)" in text


def test_thanksgiving_is_closed_but_black_friday_half_day_counts():
    ws, we = _day("2026-11-23"), _day("2026-11-27")
    initial, sessions = expected_nyse_sessions(ws, we)
    assert initial == _day("2026-11-20")
    assert sessions == tuple(_day(s) for s in "2026-11-23 2026-11-24 2026-11-25 2026-11-27".split())
    a = "2026-11-20 2026-11-23 2026-11-24 2026-11-25 2026-11-27"
    b = "2026-11-20 2026-11-23 2026-11-24 2026-11-25"
    checks = weekly_session_coverage(_pairs("AAA", a) + _pairs("BBB", b), [], ws, we)
    assert checks["full_session_n_funds"] == 1 and checks["ending_lag_tickers"] == ["BBB"]
    assert checks["internal_gap_tickers"] == []
    assert weekly_session_coverage(_pairs("AAA", a), [], ws, we)["status"] == "full_included_panel"


def test_unknown_calendar_is_not_a_full_week():
    ws, we = _day("2026-11-23"), _day("2026-11-27")
    checks = weekly_session_coverage([], [], ws, we, calendar=lambda *_: (None, ()))
    assert checks["status"] == "unknown"
    assert checks["full_session_n_funds"] is None


def test_flows_crossing_into_week_do_not_count_as_complete():
    ws, we = _day("2026-11-30"), _day("2026-12-04")
    a = "2026-11-26 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04"
    checks = weekly_session_coverage(_pairs("AAA", a), [], ws, we)
    assert checks["full_session_n_funds"] == 0
    assert checks["nonstandard_baseline_tickers"] == ["AAA"]


def test_off_session_row_does_not_earn_full_chain_even_when_endpoints_exist():
    ws, we = _day("2026-11-23"), _day("2026-11-27")
    all_endpoints_plus_holiday = "2026-11-20 2026-11-23 2026-11-24 2026-11-25 2026-11-26 2026-11-27"
    checks = weekly_session_coverage(_pairs("AAA", all_endpoints_plus_holiday), [], ws, we)
    assert checks["status"] == "partial"
    assert checks["off_session_tickers"] == ["AAA"]
    assert checks["ending_lag_tickers"] == checks["internal_gap_tickers"] == []
