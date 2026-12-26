"""December 25 incident regressions. No live requests or repository writes."""
import json
import shutil
import sys
import tarfile
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from bondflows import db, ingest
from bondflows.sources import vanguard
from bondflows.sources.base import FetchResult, FundObservation, SourceAdapter
from bondflows.sources.ici import ICIFetchResult, ICI_UNAVAILABLE
from bondflows.universe import load_universe

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_ici_bond_releases as html
import fetch_ici_weekly as workbook
import pipeline_state as state
import run_pipeline as runner


def add_day(path, day):
    with db.connect(path) as con:
        con.execute("INSERT INTO fund_daily (ticker, asof_date, retrieved_at, source) "
                    "VALUES ('AGG', ?, ?, 'iShares')", [day, day])


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    path = tmp_path / "db.duckdb"
    add_day(path, "2026-12-16")
    connect = db.connect
    monkeypatch.setattr(db, "connect", lambda: connect(path))
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setattr(sys, "argv", ["run_pipeline.py", "--alerts-ok"])
    calls, codes = {}, {}

    def step(name, script, log):
        calls[name] = script
        daily = ("Coverage: 74/124 (59.7%)\n  Vanguard         0/16 (0%)\n    - BND: 403 Client Error\n"
                 "  Invesco          0/5 (0%)\n    - GSY: 406 Client Error\n")
        return codes.get(name, 0), daily if name == "daily" else ""

    monkeypatch.setattr(runner, "_run_step", step)
    return calls, codes


def test_christmas_ici_outage_retains_core_and_warns(pipeline, tmp_path):
    calls, codes = pipeline
    codes.update(fetch_ici_weekly=ICI_UNAVAILABLE, fetch_ici_bond_releases=ICI_UNAVAILABLE)
    runner.main()
    assert (tmp_path / "outputs").read_text() == "state_ready=true\n"
    assert "--ici-degraded" in calls["export_dashboard_snapshot"]
    summary = (tmp_path / "summary").read_text()
    assert all(message in summary for message in
               ("74/124 (59.7%)", "Vanguard: 0/16", "Invesco: 0/5", "HTTP 403", "HTTP 406",
                "ICI unavailable", "combined none"))


@pytest.mark.parametrize("step,code,ready", [
    ("daily", 1, False), ("compute_flows", ICI_UNAVAILABLE, False),
    ("compute_analytics", 1, False), ("fetch_ici_weekly", 1, True),
    ("export_dashboard_snapshot", 1, True),
])
def test_hard_errors_stay_red_and_gate_promotion(pipeline, tmp_path, step, code, ready):
    calls, codes = pipeline
    codes[step] = code
    with pytest.raises(SystemExit, match="1"):
        runner.main()
    assert (tmp_path / "outputs").exists() == ready
    if step != "export_dashboard_snapshot":
        assert "export_dashboard_snapshot" not in calls


@pytest.mark.parametrize("coverage", ["", "Coverage: 0/124 (0.0%)"])
def test_no_usable_collection_is_hard_failure(pipeline, tmp_path, monkeypatch, coverage):
    monkeypatch.setattr(runner, "_run_step", lambda *a: (0, coverage))
    with pytest.raises(SystemExit):
        runner.main()
    assert not (tmp_path / "outputs").exists()


def test_ici_http_403_never_replaces_existing_weeks(pipeline, monkeypatch):
    with db.connect() as con:
        con.execute("INSERT INTO ici_etf_bond_weekly VALUES ('2026-12-09', 15, now(), 'fixture')")
    blocked = Mock(side_effect=requests.HTTPError("403 Forbidden"))
    monkeypatch.setattr(workbook, "fetch_ici_weekly", blocked)
    monkeypatch.setattr(html.requests, "get", blocked)
    for command in [workbook.main, html.main]:
        with pytest.raises(SystemExit) as exc:
            command()
        assert exc.value.code == ICI_UNAVAILABLE
    assert blocked.call_count == 3
    with db.connect() as con:
        assert con.execute("SELECT bond_total FROM ici_etf_bond_weekly").fetchall() == [(15,)]


def test_bad_ici_workbook_is_not_a_network_warning(pipeline, monkeypatch):
    monkeypatch.setattr(workbook, "fetch_ici_weekly", lambda: ICIFetchResult([], error="schema"))
    with pytest.raises(ValueError, match="schema"):
        workbook.main()


def test_ici_write_failure_rolls_back_batch(pipeline, monkeypatch):
    monkeypatch.setattr(workbook, "fetch_ici_weekly", lambda: ICIFetchResult([{}, {}]))

    def write(con, row):
        con.execute("INSERT INTO ici_weekly_flows VALUES "
                    "('2026-12-09',1,2,3,4,5,6,7,8,9,now(),'fixture')")
        raise RuntimeError("interrupted")

    monkeypatch.setattr(db, "upsert_ici_weekly_flow", write)
    with pytest.raises(RuntimeError, match="interrupted"):
        workbook.main()
    with db.connect() as con:
        assert not con.execute("SELECT * FROM ici_weekly_flows").fetchall()


def test_failed_issuers_keep_prior_rows_and_do_not_stop_healthy_funds(tmp_path):
    class Blocked(SourceAdapter):
        def __init__(self, issuer, code):
            self.name, self.code = issuer, code

        def fetch_one(self, ticker, identifier):
            raise requests.HTTPError(str(self.code))

    path = tmp_path / "db.duckdb"
    funds = [f for f in load_universe() if f.ticker in {"BND", "BKLN", "AGG"}]
    with db.connect(path) as con:
        for fund in funds:
            db.upsert_fund_daily(con, FundObservation(fund.ticker, date(2026, 12, 16), 42),
                                 retrieved_at="2026-12-17", source=fund.issuer, source_is_stale=False)
    good = Mock(name="good")
    good.name = "iShares"
    good.fetch_all.return_value = [FetchResult("AGG", observation=FundObservation("AGG", date(2026, 12, 24), 50))]
    reports = ingest.run_daily({"Vanguard": Blocked("Vanguard", 403), "Invesco": Blocked("Invesco", 406),
                                "iShares": good}, funds=funds, db_path=path, raw_dir=tmp_path)
    assert {k: v for r in reports for k, v in r.errors.items()} == {"BND": "403", "BKLN": "406"}
    with db.connect(path) as con:
        assert con.execute("SELECT ticker, shares_outstanding FROM fund_daily ORDER BY 1, 2").fetchall() == [
            ("AGG", 42), ("AGG", 50), ("BKLN", 42), ("BND", 42)]


def test_repeat_does_not_erase_shares_or_carry_them_forward(tmp_path):
    with db.connect(tmp_path / "db.duckdb") as con:
        for day, shares in [(23, 1000), (23, None), (24, None)]:
            db.upsert_fund_daily(con, FundObservation("BND", date(2026, 12, day), shares),
                                 retrieved_at="2026-12-25", source="Vanguard", source_is_stale=False)
        assert con.execute("SELECT shares_outstanding FROM fund_daily ORDER BY asof_date").fetchall() == [
            (1000,), (None,)]


def test_failed_vanguard_fetch_does_not_consume_monthly_print(tmp_path, monkeypatch):
    seen = tmp_path / "seen.json"
    monkeypatch.setattr(vanguard, "SHARES_SEEN_PATH", seen)
    adapter = vanguard.VanguardAdapter()
    closing, shares = Mock(), Mock()
    closing.json.return_value = {"nav": {"price": 99, "effectiveDate": "2026-12-24"}}
    shares.json.return_value = {"effectiveDate": "2026-11-30", "outstandingShares": 42}
    adapter._session.get = Mock(side_effect=[closing, shares, requests.Timeout()])
    with pytest.raises(requests.Timeout):
        adapter.fetch_one("BND", "0928")
    assert not seen.exists()


@pytest.fixture
def release(tmp_path, monkeypatch):
    """Simulate GitHub release assets as a separate directory."""
    monkeypatch.chdir(tmp_path)
    remote, temp = tmp_path / "remote", tmp_path / "runner"
    remote.mkdir()
    temp.mkdir()
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_RUN_ID", "51849144386")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    state.SNAPSHOT.parent.mkdir()
    state.SNAPSHOT.write_text(json.dumps({"coverage": {"latest_fund_daily_asof_date": "2026-12-24"}}))
    add_day(state.DATABASE, "2026-12-16")
    state.SEEN.parent.mkdir()
    state.SEEN.write_text('{"BND":"2026-11-30"}')
    with tarfile.open(remote / state.LEGACY, "w:gz") as tar:
        tar.add(state.DATABASE)
        tar.add(state.SEEN)
    shutil.rmtree("data")

    def gh(action, *args):
        if action == "view":
            return "\n".join(p.name for p in remote.iterdir())
        if action == "download":
            shutil.copy(remote / args[1], args[3])
        elif action == "upload":
            assert not (remote / Path(args[0]).name).exists()
            shutil.copy(args[0], remote)
        else:
            pytest.fail(action)

    monkeypatch.setattr(state, "release", gh)
    state.restore(temp)
    return remote, temp


def test_verified_roundtrip_and_legacy_backup(release, tmp_path):
    remote, temp = release
    assert (tmp_path / "output").read_text() == "refill=true\n"
    old = state.digest(remote / state.LEGACY)
    add_day(state.DATABASE, "2026-12-24")
    (state.SEEN.parent / "session.json").write_text("private")
    state.save(temp)
    assert state.digest(remote / state.LEGACY) == old
    with tarfile.open(remote / state.versions()[-1]) as tar:
        assert set(tar.getnames()) == {str(state.DATABASE), str(state.SEEN)}
    shutil.rmtree("data")
    other = tmp_path / "next"
    other.mkdir()
    state.restore(other)
    assert state.inspect_state(tmp_path)[1] == "2026-12-24"
    assert json.loads(state.SEEN.read_text()) == {"BND": "2026-11-30"}


def test_shifted_history_with_newer_max_and_more_rows_is_rejected(release):
    _, temp = release
    with db.connect(state.DATABASE) as con:
        con.execute("DELETE FROM fund_daily")
    add_day(state.DATABASE, "2026-12-23")
    add_day(state.DATABASE, "2026-12-24")
    with pytest.raises(ValueError, match="fund_daily"):
        state.save(temp)
    assert not state.versions()


def test_bad_readback_cannot_become_current(release, monkeypatch):
    remote, temp = release
    gh = state.release

    def corrupt(action, *args):
        result = gh(action, *args)
        if action == "upload":
            (remote / Path(args[0]).name).write_bytes(b"truncated")
        return result

    monkeypatch.setattr(state, "release", corrupt)
    with pytest.raises(ValueError, match="digest"):
        state.save(temp)
    assert not state.versions()


@pytest.mark.parametrize("key", ["latest_fund_daily_asof_date", "history_end"])
def test_snapshot_must_not_regress(key):
    before = {"coverage": {"latest_fund_daily_asof_date": "2026-12-24"},
              "flows": {"history_end": "2026-12-23"}}
    after = {section: dict(fields) for section, fields in before.items()}
    state.check_snapshot(before, after)
    after["flows" if key == "history_end" else "coverage"][key] = "2026-12-16"
    with pytest.raises(ValueError, match=key):
        state.check_snapshot(before, after)


def test_lost_clean_observation_is_rejected(release):
    _, temp = release
    with db.connect(state.DATABASE) as con:
        con.execute("UPDATE fund_daily SET source_is_stale = true")
    with pytest.raises(ValueError, match="source_is_stale"):
        state.save(temp)
    assert not state.versions()


def test_release_advanced_during_collection(release):
    remote, temp = release
    name = "state-2026-12-26T010000Z-1-1-" + "a" * 64 + ".tar.gz"
    (remote / name).touch()
    (remote / (name + ".ok")).write_text(name)
    with pytest.raises(RuntimeError, match="advanced"):
        state.save(temp)


def test_degraded_snapshot_and_commentary_disclose_ici_dates(pipeline, tmp_path, monkeypatch):
    import export_dashboard_snapshot as export
    from build_dashboard import snapshot_commentary
    current = json.loads((ROOT / state.SNAPSHOT).read_text())
    current["ici_weekly"] = [{"week_ended": "2026-12-09"}]
    monkeypatch.setattr(export, "build_snapshot", lambda con: current)
    output = tmp_path / "snapshot.json"
    monkeypatch.setattr(export, "OUTPUT_PATH", output)
    export.main(ici_degraded=True)
    saved = json.loads(output.read_text())
    assert saved["ici_weekly"][-1]["week_ended"] in saved["ici_warning"]
    assert "N/A (ETF)" in saved["ici_warning"]
    assert saved["ici_warning"] in snapshot_commentary(saved)["text"]


def test_workflow_saves_independently_before_publish():
    workflow = (ROOT / ".github/workflows/pipeline.yml").read_text()
    save = workflow.split("id: persist", 1)[1].split("run: python scripts/pipeline_state.py save", 1)[0]
    assert "!cancelled()" in save and "steps.restore.outcome == 'success'" in save
    assert "steps.collect.outputs.state_ready == 'true'" in save and "steps.collect.outcome" not in save
    assert workflow.index("pipeline_state.py save") < workflow.index("git push origin HEAD:master")
    assert "steps.collect.outcome == 'success' && steps.persist.outcome == 'success'" in workflow
    assert "steps.persist.outcome != 'success'" in workflow
    assert "github.event.repository.private" in workflow
    assert "--clobber" not in workflow
