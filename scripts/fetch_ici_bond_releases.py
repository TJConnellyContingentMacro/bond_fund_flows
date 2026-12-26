"""Supplement the archived combined series with ICI's public release tables."""
from __future__ import annotations

import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bondflows import db
from bondflows.sources.ici import ICI_UNAVAILABLE, USER_AGENT, MILLIONS_TO_USD

URLS = {
    "etf": "https://www.ici.org/research/stats/etf_flows",
    "combined": "https://www.ici.org/research/stats/combined_flows",
}
ROWS = {
    "total_ltf_and_etf": "total", "equity_total": "equity", "equity_domestic": "domestic",
    "equity_world": "world", "hybrid": "hybrid", "bond_total": "bond",
    "bond_taxable": "taxable", "bond_municipal": "municipal", "commodity": "commodity",
}
log = logging.getLogger(__name__)


def parse_release(html, kind):
    expected = {"bond_total": "bond"} if kind == "etf" else ROWS
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        raw = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"], recursive=False)]
               for tr in table.find_all("tr")]
        for header in raw:
            if len(header) < 3 or not all(re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", c) for c in header[1:]):
                continue
            dates = [datetime.strptime(c, "%m/%d/%Y").date() for c in header[1:]]
            if len(set(dates)) != len(dates) or dates != sorted(dates, reverse=True):
                raise ValueError("unexpected ICI date ordering")
            indexed = {r[0].casefold(): r[1:] for r in raw if len(r) == len(header)}
            if not set(expected.values()) <= indexed.keys():
                continue
            columns = {}
            for field, label in expected.items():
                cells = [v.replace(",", "").replace("−", "-") for v in indexed[label]]
                if not all(re.fullmatch(r"[+-]?\d+", v) for v in cells):
                    raise ValueError(f"non-integer amount in ICI {label}")
                columns[field] = [int(v) * MILLIONS_TO_USD for v in cells]
            return [{"week_ended": day, **{k: v[i] for k, v in columns.items()}}
                    for i, day in enumerate(dates)]
    raise ValueError("could not find dated ICI release table")


def upsert_etf(con, row, retrieved, source):
    con.execute(
        """INSERT INTO ici_etf_bond_weekly VALUES (?, ?, ?, ?)
           ON CONFLICT (week_ended) DO UPDATE SET bond_total = excluded.bond_total,
           retrieved_at = excluded.retrieved_at, source_file = excluded.source_file""",
        [row["week_ended"], row["bond_total"], retrieved, source],
    )


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    retrieved = datetime.now(timezone.utc)
    unavailable = False
    con = db.connect()
    try:
        for kind, url in URLS.items():
            try:
                resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=25)
                resp.raise_for_status()
                rows = parse_release(resp.text, kind)
            except (requests.HTTPError, requests.Timeout, requests.ConnectionError) as exc:
                unavailable = True
                log.warning("ICI %s release unavailable; retaining previously verified figures: %s", kind, exc)
                continue
            con.execute("BEGIN")
            for row in rows:
                if kind == "etf":
                    upsert_etf(con, row, retrieved, url)
                else:
                    db.upsert_ici_weekly_flow(con, {**row, "retrieved_at": retrieved, "source_file": url})
            con.execute("COMMIT")
            log.info("Stored %s dated ICI %s observations", len(rows), kind)
    finally:
        con.close()
    if unavailable:
        raise SystemExit(ICI_UNAVAILABLE)


if __name__ == "__main__":
    main()
