"""Estimate the next ICI bond ETF print from a frozen pre-release database."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

import duckdb

from export_dashboard_snapshot import _flow_views, _json_default, _starting_aum
from bondflows.universe import load_universe
from weekly_ici_comparison import build_ici_comparison

LABELS = Path(__file__).resolve().parents[1] / "research/ici_nowcast/release_vintages.csv"
# This is the reporting boundary before the earliest label in the seed ledger.
FIRST_BOUNDARY = date(2026, 10, 14)


def labels_as_of(as_of, path):
    with path.open(newline="") as source:
        rows = sorted(csv.DictReader(source), key=lambda r: r["published"])
    labels = {}
    for row in rows:
        if date.fromisoformat(row["published"]) <= as_of:
            labels[date.fromisoformat(row["period_end"])] = Decimal(row["bond_usd_millions"]) * 1_000_000
    return labels


def estimate(database, as_of, end, labels_path=LABELS):
    labels = labels_as_of(as_of, labels_path)
    if not labels or not max(labels) < end <= as_of:
        raise ValueError("Supply an unreported period end and a vintage dated on or after it")
    if not 6 <= (end - max(labels)).days <= 8:
        raise ValueError("Update the dated release ledger to the preceding ICI boundary")
    funds = load_universe()
    with duckdb.connect(str(database), read_only=True) as con:
        last = con.execute("SELECT max(retrieved_at)::DATE FROM fund_daily").fetchone()[0]
        if last != as_of:
            raise ValueError(f"Expected the archived database whose last retrieval was {as_of}, got {last}")
        _, panel = _flow_views(con, funds, set())
    boundaries = sorted({FIRST_BOUNDARY, *labels, end})
    periods = [{"week_ended": d, "bond_total": None} for d in boundaries]
    # Supply only the intended boundaries. Do not let a newer release table in
    # the working database introduce later labels or redefine historical windows.
    with duckdb.connect() as blank:
        blank.execute("CREATE TABLE ici_etf_bond_weekly(week_ended DATE, bond_total DECIMAL)")
        rows = build_ici_comparison(panel, periods, funds, con=blank, include_members=True)
    training = [r for r in rows if r["week_end"] in labels and r["panel_total"] is not None]
    if not rows or rows[-1]["week_end"] != end:
        raise ValueError("Target period has no panel history")
    target = rows[-1]
    if len(training) < 3 or target["panel_total"] is None:
        raise ValueError("Insufficient matched history or missing target-period observations")
    gaps = [labels[r["week_end"]] - r["panel_total"] for r in training]
    sample = target["panel_total"]
    members = target["members"]
    target_rows = [r for r in panel if r["ticker"] in members
                   and target["week_start"] <= r["flow_date"] <= end]
    muni = {fund.ticker for fund in funds if fund.sleeve == "muni"}
    core = {fund.ticker for fund in funds if fund.issuer in {"iShares", "SSGA"}}
    def core_flow(row):
        return sum((v for t, v in row["members"].items() if t in core), Decimal(0))

    core_gaps = [labels[r["week_end"]] - core_flow(r) for r in training]
    def muni_flow(row):
        return sum((flow for ticker, flow in row["members"].items() if ticker in muni), Decimal(0))

    return {
        "vintage": as_of, "period_start": target["week_start"], "period_end": end,
        "sample_usd": sample, "funds": target["panel_n_funds"], "coverage": target["coverage_note"],
        "core_funds": len(core.intersection(members)),
        "core_sample_usd": core_flow(target),
        "core_forecast_usd": core_flow(target) + median(core_gaps),
        "sample_aum": _starting_aum(target_rows, sample),
        "sample_muni_usd": muni_flow(target),
        "fund_flows_usd": dict(sorted(members.items())),
        "last_two_gap_sensitivity_usd": sample + median(gaps[-2:]),
        "training_periods": len(gaps), "median_gap_usd": median(gaps),
        "nowcast_usd": sample + median(gaps),
        "prior_print_baseline_usd": labels[max(labels)],
        "mean_print_baseline_usd": mean(labels[r["week_end"]] for r in training),
        "history": [{"end": r["week_end"], "funds": r["panel_n_funds"], "sample_usd": r["panel_total"],
                     "sample_muni_usd": muni_flow(r), "ici_usd": labels[r["week_end"]], "gap_usd": gap} for r, gap in zip(training, gaps)],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("vintage", type=date.fromisoformat)
    parser.add_argument("period_end", type=date.fromisoformat)
    parser.add_argument("--labels", type=Path, default=LABELS)
    args = parser.parse_args()
    print(json.dumps(estimate(args.database, args.vintage, args.period_end, args.labels),
                     default=_json_default, indent=2))
