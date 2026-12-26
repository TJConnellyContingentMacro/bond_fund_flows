"""Single daily entrypoint, SPEC.md §8 ("Operations"). Runs every pipeline
script in order, logs each step's output to logs/, and prints a fail-loudly
alert summary at the end. Exits non-zero if anything needs attention, so a
scheduler (Windows Task Scheduler, cron) can surface a failed run instead of
silently swallowing it.

**Schwab needs a display.** Its adapter (called from daily.py) launches a
real, headed Chrome window — confirmed during discovery as the only way past
Akamai's bot-blocking. Locally that means an interactive desktop session; the
GitHub Actions run (.github/workflows/pipeline.yml) uses a virtual display.

Usage:
    python scripts/run_pipeline.py [--alerts-ok]

--alerts-ok exits 0 when steps succeed but alerts fired (the cloud run uses
it so a chronic coverage alert or unavailable ICI feed is visible without
failing the run). Git publication is a separate workflow step. Alerts are
also written to $GITHUB_STEP_SUMMARY when that is set.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bondflows import db  # noqa: E402
from bondflows.sources.ici import ICI_UNAVAILABLE  # noqa: E402

ICI_STEPS = {"fetch_ici_weekly", "fetch_ici_bond_releases"}
LOG_DIR = PROJECT_ROOT / "logs"

# SPEC.md §8: "Alert on: adapter exception, coverage below threshold, any
# fund with |OGR| > 10% in a day, any sleeve z-score beyond ±4, split
# candidates awaiting review." The coverage threshold itself isn't specified
# in SPEC.md — 90% is a starting point, not a figure derived from anything;
# revisit once real daily coverage variance is observed.
COVERAGE_ALERT_THRESHOLD_PCT = 90.0
OGR_ALERT_THRESHOLD = Decimal("0.10")
ZSCORE_ALERT_THRESHOLD = Decimal("4")

STEPS: list[tuple[str, str]] = [
    ("backfill_gaps", "scripts/backfill_gaps.py"),
    ("daily", "scripts/daily.py"),
    # SSGA's live page rounds shares to 10,000; its history file is exact and refills missed days.
    ("ssga_history", "scripts/backfill_history.py --issuers SSGA --days 10"),
    ("compute_flows", "scripts/compute_flows.py"),
    ("compute_analytics", "scripts/compute_analytics.py"),
    ("fetch_overlay_holdings", "scripts/fetch_overlay_holdings.py"),
    ("fetch_mbs_weights", "scripts/fetch_mbs_weights.py"),
    ("compute_mbs_flows", "scripts/compute_mbs_flows.py"),
    ("fetch_ici_weekly", "scripts/fetch_ici_weekly.py"),
    ("fetch_ici_bond_releases", "scripts/fetch_ici_bond_releases.py"),
]

_COVERAGE_RE = re.compile(r"Coverage:\s*(\d+)/(\d+)\s*\(([\d.]+)%\)")


def _run_step(name: str, script_path: str, log_lines: list[str]) -> tuple[int, str]:
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / script_path.split()[0]), *script_path.split()[1:]],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    status = "OK" if result.returncode == 0 else f"FAILED (exit {result.returncode})"
    if name in ICI_STEPS and result.returncode == ICI_UNAVAILABLE:
        status = "DEGRADED (source unavailable)"
    log_lines.append(f"\n===== {name} — {status} =====")
    log_lines.append(output.rstrip())
    print(f"[{name}] {status}")
    return result.returncode, output


def _check_alerts(con, run_date: date, daily_output: str) -> list[str]:
    alerts: list[str] = []

    coverage_match = _COVERAGE_RE.search(daily_output)
    if coverage_match:
        fetched, expected, pct = coverage_match.groups()
        if float(pct) < COVERAGE_ALERT_THRESHOLD_PCT:
            alerts.append(f"Coverage {fetched}/{expected} ({pct}%) is below the {COVERAGE_ALERT_THRESHOLD_PCT}% threshold")
    else:
        alerts.append("Could not find a 'Coverage: X/Y (Z%)' line in daily.py's output")

    ogr_rows = con.execute(
        """
        SELECT ticker, organic_growth_rate FROM fund_flows
        WHERE flow_date = ? AND organic_growth_rate IS NOT NULL
          AND ABS(organic_growth_rate) > ?
        ORDER BY ABS(organic_growth_rate) DESC
        """,
        [run_date, OGR_ALERT_THRESHOLD],
    ).fetchall()
    for ticker, ogr in ogr_rows:
        alerts.append(f"{ticker}: |OGR| = {float(ogr) * 100:.1f}% on {run_date} (> {float(OGR_ALERT_THRESHOLD) * 100:.0f}% threshold)")

    zscore_rows = con.execute(
        """
        SELECT cut, zscore_252d FROM flow_aggregates
        WHERE asof_date = ? AND zscore_252d IS NOT NULL AND ABS(zscore_252d) > ?
        ORDER BY ABS(zscore_252d) DESC
        """,
        [run_date, ZSCORE_ALERT_THRESHOLD],
    ).fetchall()
    for cut, z in zscore_rows:
        alerts.append(f"{cut}: z-score {float(z):.2f} on {run_date} (beyond ±{ZSCORE_ALERT_THRESHOLD})")

    suspect_rows = con.execute(
        "SELECT ticker, flow_date FROM fund_flows WHERE flag = 'suspect' ORDER BY flow_date DESC"
    ).fetchall()
    for ticker, flow_date in suspect_rows:
        alerts.append(f"{ticker}: split candidate awaiting review on {flow_date} — confirm or reject in splits.csv")

    return alerts


def _write_step_summary(run_date: date, failed_steps: list[str], alerts: list[str]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    lines = [f"## bondflows pipeline, {run_date.isoformat()}", ""]
    if failed_steps:
        lines.append(f"**Failed steps:** {', '.join(failed_steps)}")
        lines.append("")
    lines.append("### Alerts" if alerts else "No alerts.")
    lines.extend(f"- {alert}" for alert in alerts)
    with open(summary_path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--alerts-ok", action="store_true", help="exit 0 if only alerts (no step failures) fired")
    args = parser.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    run_date = datetime.now(timezone.utc).date()
    log_lines: list[str] = [f"bondflows pipeline run — {datetime.now(timezone.utc).isoformat()}"]

    step_outputs: dict[str, str] = {}
    failed_steps: list[str] = []
    unavailable = []
    for name, script_path in STEPS:
        returncode, output = _run_step(name, script_path, log_lines)
        step_outputs[name] = output
        if name in ICI_STEPS and returncode == ICI_UNAVAILABLE:
            unavailable.append(name)
        elif returncode != 0:
            failed_steps.append(name)

    daily = step_outputs.get("daily", "")
    coverage = _COVERAGE_RE.search(daily)
    if not coverage or not 0 < int(coverage[1]) <= int(coverage[2]):
        failed_steps.append("missing or invalid daily collection")

    # Mark only a completed core run eligible, before reporting or export.
    # The workflow independently validates it against the untouched restore.
    if not (set(failed_steps) - ICI_STEPS) and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("state_ready=true", file=out)

    con = db.connect()
    try:
        alerts = _check_alerts(con, run_date, daily)
        if unavailable:
            combined, etf = con.execute(
                "SELECT (SELECT max(week_ended) FROM ici_weekly_flows), "
                "(SELECT max(week_ended) FROM ici_etf_bond_weekly)"
            ).fetchone()
            alerts.append(f"ICI unavailable ({', '.join(unavailable)}). Latest stored weeks: "
                          f"combined {combined or 'none'}, ETF {etf or 'none'}.")
        # Avoid presenting unimplemented adapters as fresh outages.
        unsupported = daily.count(": no adapter built yet")
        if unsupported:
            alerts.append(f"{unsupported} funds have no loaded adapter")
        for issuer, fetched, expected, details in re.findall(
            r"^  (\S.+?) +(\d+)/(\d+) \(\d+%\)\n((?:    - .*\n?)*)", daily + "\n", re.M
        ):
            if fetched != expected and "no adapter built yet" not in details:
                codes = sorted(set(re.findall(r"\b(\d{3}) Client Error", details)))
                reason = f" (HTTP {', '.join(codes)})" if codes else ""
                alerts.append(f"{issuer}: {fetched}/{expected} retrieved{reason}")
    finally:
        con.close()

    if not failed_steps:
        script = "scripts/export_dashboard_snapshot.py"
        if unavailable:
            script += " --ici-degraded"
        rc, _ = _run_step("export_dashboard_snapshot", script, log_lines)
        if rc:
            failed_steps.append("export_dashboard_snapshot")
    else:
        log_lines.append("Snapshot withheld due to failed steps.")

    for name in failed_steps:
        alerts.insert(0, f"Failure: {name} — see logs/ for details")

    _write_step_summary(run_date, failed_steps, alerts)

    log_path = LOG_DIR / f"pipeline_{run_date:%Y%m%d}.log"
    log_path.write_text("\n".join(log_lines), encoding="utf-8")

    print(f"\nLog written to {log_path}")
    if alerts:
        print("\nALERTS:")
        for alert in alerts:
            print(f"  - {alert}")
        if not args.alerts_ok or failed_steps:
            sys.exit(1)
    else:
        print("\nNo alerts.")


if __name__ == "__main__":
    main()
