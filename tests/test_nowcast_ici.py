import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from nowcast_ici import LABELS, estimate, labels_as_of


def test_release_revision_only_available_after_publication():
    period = date(2026, 11, 18)
    assert labels_as_of(date(2026, 12, 5), LABELS)[period] == 1_741_000_000
    assert labels_as_of(date(2026, 12, 12), LABELS)[period] == 1_848_000_000


def test_refuses_to_forecast_a_known_release(tmp_path):
    with pytest.raises(ValueError, match="unreported period"):
        estimate(tmp_path / "unused", date(2026, 12, 12), date(2026, 12, 2))


def test_refuses_later_database(tmp_path):
    db = tmp_path / "vintage.db"
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE TABLE fund_daily AS SELECT TIMESTAMP '2026-12-12' AS retrieved_at")
    with pytest.raises(ValueError, match="archived database"):
        estimate(db, date(2026, 12, 5), date(2026, 12, 2))


def test_study_scores_only_verified_releases_and_keeps_forward_estimate():
    from ici_study_table import study_html
    html = study_html({"ici_comparison": [{"week_end": "2026-12-09", "ici_etf_bond": 0}]})
    for label in ["Mean absolute error (2 releases)", "+10.48", "64/64", "3.29", "1.73", "Pending", "+0.00B"]:
        assert label in html
