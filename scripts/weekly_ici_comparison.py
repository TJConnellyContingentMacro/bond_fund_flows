"""Compare a like-dated ETF subset with ICI estimates, not a dollar reconciliation."""
from datetime import timedelta
from decimal import Decimal

from bondflows.analytics import BILL_LIKE_SUBSLEEVES
from weekly_session_coverage import expected_nyse_sessions


def _direction(panel, ici):
    if panel is None or ici is None:
        return None
    if panel == 0 or ici == 0:
        return "flat"
    return "same" if (panel > 0) == (ici > 0) else "opposite"


def build_ici_comparison(panel, ici_weekly, funds, *, con, include_members=False):
    if not panel:
        return []
    combined = {r["week_ended"]: r["bond_total"] for r in ici_weekly}
    etf = dict(con.execute("SELECT week_ended, bond_total FROM ici_etf_bond_weekly").fetchall())
    dates = sorted(combined.keys() | etf.keys())
    by_ticker = {}
    for row in panel:
        by_ticker.setdefault(row["ticker"], []).append(row)
    earliest = min(r["prior_date"] for r in panel)
    latest = max(r["flow_date"] for r in panel)
    bill_tickers = {f.ticker for f in funds if f.sub_sleeve in BILL_LIKE_SUBSLEEVES}
    output = []
    for previous, end in zip(dates, dates[1:]):
        if end < earliest:
            continue
        start = previous + timedelta(days=1)
        prior_session, sessions = expected_nyse_sessions(start, end)
        expected_pairs = tuple(zip((previous, *sessions[:-1]), sessions)) if prior_session == previous else ()
        members = {}
        candidate_count = 0
        complete_sessions = 0
        for ticker, series in by_ticker.items():
            window = sorted((r for r in series if previous < r["flow_date"] <= end),
                            key=lambda r: r["flow_date"])
            if not window:
                continue
            candidate_count += 1
            # Don't prorate a change spanning the boundary. Only use funds where a
            # contiguous chain runs from the preceding ICI close to the current one.
            if window[0]["prior_date"] != previous or window[-1]["flow_date"] != end:
                continue
            if any(a["flow_date"] != b["prior_date"] for a, b in zip(window, window[1:])):
                continue
            if any(r["flag"] == "suspect" for r in window):
                continue
            members[ticker] = sum((r["flow_usd"] for r in window), Decimal(0))
            complete_sessions += tuple((r["prior_date"], r["flow_date"]) for r in window) == expected_pairs

        if not 6 <= (end - previous).days <= 8:
            status = "Missing adjacent ICI reporting period"
        elif latest < end:
            status = "Panel has not reached ICI period-end"
        elif not members:
            status = "No funds with both boundary observations"
        else:
            status = None
        amount = None if status else sum(members.values(), Decimal(0))
        non_bills = {k: v for k, v in members.items() if k not in bill_tickers}
        notes = [] if status is None else [status]
        if not status and len(members) != candidate_count:
            notes.append(f"{candidate_count - len(members)} of {candidate_count} participating funds lacked a clean, continuous interval")
        if not status and expected_pairs and complete_sessions < len(members):
            notes.append(f"{len(members) - complete_sessions} of {len(members)} included funds lacked at least one scheduled session pair")
        output.append({
            "week_start": start, "week_end": end,
            "panel_total": amount,
            "panel_ex_bills": sum(non_bills.values(), Decimal(0)) if not status and non_bills else None,
            "panel_n_funds": len(members) if not status else 0,
            "ici_etf_bond": etf.get(end), "ici_combined_bond": combined.get(end),
            "direction_etf": _direction(amount, etf.get(end)),
            "direction_combined": _direction(amount, combined.get(end)),
            "coverage_note": "; ".join(notes) or None,
        })
        if include_members:
            output[-1]["members"] = members if not status else {}
    return output
