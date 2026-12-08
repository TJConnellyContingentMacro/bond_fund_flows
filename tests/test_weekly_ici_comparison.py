import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fetch_ici_bond_releases import parse_release, upsert_etf
from weekly_ici_comparison import build_ici_comparison
from bondflows import db


def _row(ticker, prior, end, amount, flag="clean"):
    return dict(ticker=ticker, prior_date=date.fromisoformat(prior),
                flow_date=date.fromisoformat(end), flow_usd=Decimal(amount), flag=flag)


def test_holiday_window_alignment_and_scope(tmp_path):
    start, end = date(2026, 11, 18), date(2026, 11, 24)
    combined = [dict(week_ended=start, bond_total=-5115), dict(week_ended=end, bond_total=-4219)]
    funds = [SimpleNamespace(ticker="BILL", sub_sleeve="bills")]
    with db.connect(tmp_path / "db") as con:
        upsert_etf(con, dict(week_ended=end, bond_total=11434), end, "fixture")
        result, = build_ici_comparison([
            _row("BILL", "2026-11-18", "2026-11-20", 20),
            _row("BILL", "2026-11-20", "2026-11-24", 10, "imputed"),
            _row("AGG", "2026-11-18", "2026-11-20", -5),
            _row("AGG", "2026-11-20", "2026-11-24", 1),
            _row("AGG", "2026-11-24", "2026-11-27", -999),
            _row("CROSS", "2026-11-17", "2026-11-19", 999),
            _row("CROSS", "2026-11-20", "2026-11-24", 999),
            _row("LAG", "2026-11-18", "2026-11-20", 999),
        ], combined, funds, con=con)
    assert result["week_start"] == date(2026, 11, 19)
    assert result["week_end"] == end
    assert result["panel_total"] == 26
    assert result["panel_ex_bills"] == -4
    assert result["panel_n_funds"] == 2
    assert result["direction_etf"] == "same" and result["direction_combined"] == "opposite"
    assert "2 of 4" in result["coverage_note"]
    assert "2 of 2 included funds lacked at least one scheduled session pair" in result["coverage_note"]


def test_eight_day_window_counts_only_trading_sessions_in_coverage(tmp_path):
    start, end = date(2026, 11, 24), date(2026, 12, 2)
    days = ["2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"]
    rows = [_row("COMPLETE", a, b, 10) for a, b in zip(days, days[1:])]
    # Nov. 26 was closed; Nov. 27 was a session, despite the early close.
    missing = [d for d in days if d != "2026-11-27"]
    rows += [_row("GAP", a, b, 10) for a, b in zip(missing, missing[1:])]
    with db.connect(tmp_path / "db") as con:
        upsert_etf(con, dict(week_ended=end, bond_total=8152), end, "fixture")
        result, = build_ici_comparison(rows, [dict(week_ended=start, bond_total=5)], [], con=con)
    assert result["week_start"] == date(2026, 11, 25)
    assert result["panel_total"] == 90 and result["panel_n_funds"] == 2
    assert result["ici_combined_bond"] is None and result["direction_etf"] == "same"
    assert result["coverage_note"] == "1 of 2 included funds lacked at least one scheduled session pair"


def test_does_not_compare_partial_panel_period(tmp_path):
    start, end = date(2026, 11, 18), date(2026, 11, 24)
    with db.connect(tmp_path / "db") as con:
        result, = build_ici_comparison([_row("AGG", "2026-11-18", "2026-11-20", 80)],
            [dict(week_ended=start, bond_total=3), dict(week_ended=end, bond_total=8)], [], con=con)
    assert result["panel_total"] is None
    assert result["direction_combined"] is None
    assert result["ici_etf_bond"] is None
    assert result["coverage_note"] == "Panel has not reached ICI period-end"


def test_public_table_only_reads_bond_row_and_correct_units():
    html = """<table><tr><th></th><th>11/24/2026</th><th>11/18/2026</th></tr>
    <tr><td>Bond</td><td>11,434</td><td>1,741</td></tr>
    <tr><td>Taxable</td><td>9,199</td><td>2,223</td></tr></table>"""
    rows = parse_release(html, "etf")
    assert rows == [
        dict(week_ended=date(2026, 11, 24), bond_total=11434000000),
        dict(week_ended=date(2026, 11, 18), bond_total=1741000000),
    ]
