"""Renders dashboard/index.html from dashboard/template.html, snapshot.json and
(optionally) commentary.json. Stdlib only so the cloud refresh routine can run it.

Usage:
    python scripts/build_dashboard.py
"""

from __future__ import annotations

import json
from pathlib import Path

from ici_study_table import study_html

DASHBOARD_DIR = Path(__file__).resolve().parents[1] / "dashboard"
PLACEHOLDERS = ("__SNAPSHOT_JSON__", "__COMMENTARY_JSON__")


def embed_json(obj) -> str:
    # "</" inside a <script> block would end it early.
    return json.dumps(obj).replace("</", "<\\/")


def render(template: str, snapshot: dict, commentary: dict | None) -> str:
    for placeholder in PLACEHOLDERS:
        if template.count(placeholder) != 1:
            raise ValueError(f"template must contain {placeholder} exactly once")
    return template.replace("__ICI_STUDY__", study_html(snapshot)).replace("__SNAPSHOT_JSON__", embed_json(snapshot)).replace(
        "__COMMENTARY_JSON__", embed_json(commentary)
    )


def snapshot_commentary(snapshot: dict) -> dict | None:
    flows = snapshot.get("flows", {})
    latest = flows.get("latest_week")
    if not latest:
        return None
    weeks = flows["weekly"]
    week = weeks[-1]
    funds = latest["by_fund"]
    total = week["total"]
    def amount(value):
        return f"{value / 1e9:+.2f}B"

    observations = [f["to_date"] for f in funds]
    session = week.get("session_coverage") or {}
    status = "partial" if session.get("status") == "partial" or (not session and min(observations) < week["week_end"]) else (
        "fully observed included-panel" if session.get("status") == "full_included_panel"
        else "coverage-unverified"
    )
    paragraphs = [
        f"For the {status} week ending {week['week_end']}, {len(funds)} funds reported "
        f"net flows of USD {amount(total)}. Rates contributed {amount(week['rates'])}, "
        f"credit {amount(week['credit'])} and mixed funds {amount(week['mixed_other'])}. "
        f"The latest flow observation is dated {max(observations)}.",
    ]
    if session.get("full_session_n_funds") is not None:
        labels = (
            ("ending_lag_tickers", "ended before the last scheduled session"),
            ("late_start_tickers", "started after the prior-week close"),
            ("internal_gap_tickers", "missed an internal session"),
            ("nonstandard_baseline_tickers", "started before the prior-week close"),
            ("off_session_tickers", "used a non-trading date in an observation pair"),
        )
        notes = [f"{len(session[key])} {label}" for key, label in labels if session.get(key)]
        line = (f"{session['full_session_n_funds']} of {len(funds)} included funds have "
                f"all {len(session['expected_flow_dates'])} scheduled NYSE flow observations.")
        if notes:
            line += " Incomplete observations: " + "; ".join(notes) + " (counts can overlap)."
        paragraphs.append(line)
    if session.get("excluded_catchup_tickers"):
        paragraphs.append(f"Excluded catch-up intervals for "
                          f"{len(session['excluded_catchup_tickers'])} fund(s) from the weekly flow totals.")
    largest = max(funds, key=lambda f: abs(f["flow_usd"]))
    value = largest["flow_usd"]
    paragraphs.append(f"{largest['ticker']} contributed USD {amount(value)}. "
                      f"The remaining funds netted {amount(total - value)}.")
    cov = snapshot["coverage"]
    counts = [w["n_funds"] for w in weeks]
    paragraphs.append(f"Weekly participation ranged from {min(counts)} to {max(counts)} funds. "
                      f"On the snapshot UTC date, {cov['total_covered_today']} of "
                      f"{cov['total_expected']} core funds had retrievals. "
                      f"{cov['total_covered']} have observations on record. "
                      "Missing observations are excluded from the flow totals.")
    for issuer, stats in cov["by_issuer"].items():
        if stats["covered"] and not stats["covered_today"]:
            paragraphs.append(f"{issuer} had no retrievals on the snapshot date "
                              f"({stats['expected']} core funds).")
    for group in flows["missing"]:
        paragraphs.append(f"{group['issuer']}: {len(group['tickers'])} funds lack a flow "
                          f"({group['reason']}).")
    checks = [(sum(f["flow_usd"] for f in funds), total, "latest fund rows")]
    for w in weeks:
        checks.append((sum(w[k] for k in ("rates", "credit", "mixed_other")),
                       w["total"], f"categories for {w['week_start']}"))
    sleeves = flows["sleeves_recent"]
    checks.append((sum(r["flow_usd"] for r in sleeves["by_sleeve"]),
                   sum(w["total"] for w in weeks if w["week_start"] >= sleeves["start"]),
                   "recent sleeves"))
    for observed, expected, label in checks:
        if abs(observed - expected) > 0.011:
            paragraphs.append(f"Reconciliation warning: {label} differ from the headline "
                              f"by USD {observed - expected:+,.2f}.")
    if snapshot.get("ici_warning"):
        paragraphs.append(snapshot["ici_warning"])
    ici = snapshot.get("ici_weekly", [])
    residuals = []
    for row in ici:
        values = [row.get(key) for key in ("bond_total", "bond_taxable", "bond_municipal")]
        if None not in values:
            difference = values[0] - values[1] - values[2]
            if abs(difference) >= 1:
                residuals.append(f"{row['week_ended']} ({difference / 1e6:+g}M)")
    if residuals:
        paragraphs.append("ICI reported bond totals differ from taxable plus municipal "
                          "components on " + ", ".join(residuals) + " USD. "
                          "The ICI series is separate from the ETF panel.")
    return {"snapshot_generated_at": snapshot["generated_at"], "text": "\n\n".join(paragraphs)}


def main(dashboard_dir: Path = DASHBOARD_DIR) -> None:
    template = (dashboard_dir / "template.html").read_text(encoding="utf-8")
    snapshot = json.loads((dashboard_dir / "snapshot.json").read_text(encoding="utf-8"))
    commentary_path = dashboard_dir / "commentary.json"
    commentary = snapshot_commentary(snapshot)
    commentary_path.write_text(json.dumps(commentary, indent=2) + "\n", encoding="utf-8")
    (dashboard_dir / "index.html").write_text(render(template, snapshot, commentary), encoding="utf-8")
    print(f"Wrote {dashboard_dir / 'index.html'}")


if __name__ == "__main__":
    main()
