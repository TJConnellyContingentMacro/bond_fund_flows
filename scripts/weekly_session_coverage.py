"""NYSE-session completeness, separate from the inclusive weekly dollar estimate."""
from datetime import timedelta
from functools import lru_cache


@lru_cache(maxsize=128)
def expected_nyse_sessions(week_start, week_end):
    """Return the prior session plus scheduled in-week sessions (half-days count)."""
    try:
        import exchange_calendars as xcals

        calendar = xcals.get_calendar("XNYS")
        dates = [s.date() for s in calendar.sessions_in_range(
            week_start - timedelta(days=14), week_end
        )]
    except (ImportError, ValueError):
        return None, ()
    before = [d for d in dates if d < week_start]
    return (before[-1] if before else None), tuple(d for d in dates if d >= week_start)


def weekly_session_coverage(rows, excluded_rows, week_start, week_end, *, calendar=None):
    """Measure observation coverage; do not add/subtract flows or change their denominator.

    Per-fund reasons may overlap. Catch-up exclusions are counted separately
    because an excluded interval can coexist with an included interval.
    """
    prior, sessions = (calendar or expected_nyse_sessions)(week_start, week_end)
    excluded = sorted({r["ticker"] for r in excluded_rows})
    result = {
        "status": "unknown",
        "expected_flow_dates": list(sessions),
        "expected_starting_close": prior,
        "full_session_n_funds": None,
        "ending_lag_tickers": [],
        "late_start_tickers": [],
        "internal_gap_tickers": [],
        "nonstandard_baseline_tickers": [],
        "off_session_tickers": [],
        "excluded_catchup_tickers": excluded,
    }
    if not prior or not sessions:
        return result
    expected_pairs = set(zip((prior, *sessions[:-1]), sessions))
    by_fund = {}
    for row in rows:
        by_fund.setdefault(row["ticker"], []).append(row)
    complete = 0
    for ticker, entries in sorted(by_fund.items()):
        flow_dates = {r["flow_date"] for r in entries}
        pairs = {(r["prior_date"], r["flow_date"]) for r in entries}
        first_prior = min(r["prior_date"] for r in entries)
        last = max(flow_dates)
        if sessions[-1] not in flow_dates:
            result["ending_lag_tickers"].append(ticker)
        if first_prior > prior:
            result["late_start_tickers"].append(ticker)
        if first_prior < prior:
            result["nonstandard_baseline_tickers"].append(ticker)
        if any(prior < d <= week_end and d not in sessions for pair in pairs for d in pair):
            result["off_session_tickers"].append(ticker)
        if any(first_prior < day < last and day not in flow_dates for day in sessions):
            result["internal_gap_tickers"].append(ticker)
        complete += pairs == expected_pairs
    result["full_session_n_funds"] = complete
    result["status"] = "full_included_panel" if complete == len(by_fund) and not excluded else "partial"
    return result
