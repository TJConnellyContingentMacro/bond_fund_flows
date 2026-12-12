"""Render the dated, pre-release research scorecard during the Pages build."""
import csv
import json
from html import escape
from pathlib import Path
from statistics import mean

STUDY = Path(__file__).resolve().parents[1] / "research" / "ici_nowcast"
METHODS = [
    ("ICI historical average", "mean_print_baseline_usd"),
    ("iShares + State Street, gap-adjusted", "core_forecast_usd"),
    ("Expanded sample, gap-adjusted", "nowcast_usd"),
    ("Expanded sample, observed flow", "sample_usd"),
    ("iShares + State Street, observed flow", "core_sample_usd"),
    ("Previous ICI release", "prior_print_baseline_usd"),
]


def table(headers, rows):
    head = "".join(f'<th scope="col">{escape(str(c))}</th>' for c in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def dollars(value):
    return f"{value / 1e9:+.2f}"


def study_html(snapshot):
    runs = json.loads((STUDY / "frozen_runs.json").read_text())
    with (STUDY / "release_vintages.csv").open() as source:
        ledger = sorted(csv.DictReader(source), key=lambda row: row["published"])
    actuals = {}
    for run in runs:
        for row in ledger:
            if row["period_end"] == run["period_end"] and row["published"] > run["vintage"]:
                actuals[run["period_end"]] = int(row["bond_usd_millions"]) * 1_000_000
                break
    scored = [r for r in runs if r["period_end"] in actuals]
    periods = [r["period_end"] for r in runs]
    rows = []
    for label, key in METHODS:
        mae = mean(abs(r[key] - actuals[r["period_end"]]) for r in scored) if scored else None
        rows.append([label, *(dollars(r[key]) for r in runs), f"{mae / 1e9:.2f}" if mae is not None else "Pending"])
    rows.append(["ICI first release", *(dollars(actuals[p]) if p in actuals else "Pending" for p in periods), ""])
    scorecard = table(["Method / USD billions", *periods, f"Mean absolute error ({len(scored)} releases)"], rows)
    coverage = []
    for r in runs:
        a = r["sample_aum"]
        coverage.append([r["period_end"], r["vintage"], r["training_periods"], r["core_funds"], r["funds"],
                         f'{a["n_funds_with_starting_aum"]}/{r["funds"]}',
                         f'{a["starting_aum_usd"]/1e9:,.1f}' if a["starting_aum_usd"] is not None else "Unknown",
                         f'{a["flow_bps_of_starting_aum"]:+.1f}' if a["flow_bps_of_starting_aum"] is not None else "Unknown",
                         r["coverage"] or "All included session pairs observed"])
    matched = {row["week_end"]: row.get("ici_etf_bond") for row in snapshot.get("ici_comparison", [])}
    observed = []
    for p in periods:
        if p not in actuals and matched.get(p) is not None:
            observed.append(f'<p class="note">The dashboard now reports {dollars(matched[p])}B for {p}. '
                            'Scoring awaits verification of the first published figure.</p>')
    return scorecard + '<h3>Inputs available before release</h3>' + table(
        ["ICI period end", "Data frozen", "Training weeks", "Two-issuer funds", "Expanded funds",
         "AUM verified", "Starting AUM ($B)", "Sample flow (bp)", "Coverage"], coverage) + "".join(observed)
