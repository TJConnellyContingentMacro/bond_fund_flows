"""Release checkpoints for the serialized Actions job. Run from the repo root."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

DATABASE = Path("data/bondflows.duckdb")
SEEN = Path("data/.state/vanguard_shares_seen.json")
SNAPSHOT = Path("dashboard/snapshot.json")
LEGACY = "state.tar.gz"
VERSION = re.compile(r"state-(\d{4}-\d\d-\d\d)T\d{6}Z-\d+-\d+-([0-9a-f]{64})\.tar\.gz")


def release(action, *args):
    return subprocess.check_output(
        ["gh", "release", action, os.environ["STATE_TAG"], *args], text=True
    )


def versions():
    names = release("view", "--json", "assets", "--jq", ".assets[].name").splitlines()
    # A failed or interrupted upload is never selected on the next run.
    found = sorted(n[:-3] for n in names if n.endswith(".ok") and VERSION.fullmatch(n[:-3]))
    if found and found[-1] not in names:
        raise RuntimeError("Latest verified checkpoint is missing")
    if not found and LEGACY not in names:
        raise RuntimeError("No checkpoint found. Never initialize an empty database.")
    return found


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def unpack(path, root):
    match = VERSION.fullmatch(path.name)
    if not match and path.name != LEGACY:
        raise ValueError("Unrecognized checkpoint")
    if match and digest(path) != match[2]:
        raise ValueError("Checkpoint digest mismatch")
    with tarfile.open(path, "r:gz") as archive:
        for rel in (DATABASE, SEEN):
            if rel == SEEN and str(rel) not in archive.getnames():
                continue
            member = archive.getmember(str(rel))
            if not member.isfile():
                raise ValueError(f"Invalid archive member {rel}")
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def inspect_state(root):
    """Compare actual keys. Newer dates or larger counts can hide lost history."""
    path = root / DATABASE
    if Path(f"{path}.wal").exists():
        raise ValueError("Uncheckpointed DuckDB WAL")
    with duckdb.connect(str(path), read_only=True) as con:
        daily = set(con.execute("SELECT ticker, asof_date FROM fund_daily").fetchall())
        if not daily:
            raise ValueError("Empty fund_daily")
        keys = {"fund_daily": daily}
        # Missing is allowed on new observations. A retry may not erase an
        # existing value or turn an earlier clean observation stale.
        for field in ("shares_outstanding", "nav_per_share", "total_net_assets",
                      "market_close", "effective_duration", "spread_duration", "source_is_stale"):
            condition = "NOT source_is_stale" if field == "source_is_stale" else f"{field} IS NOT NULL"
            keys[field] = set(con.execute(
                f"SELECT ticker, asof_date FROM fund_daily WHERE {condition}"
            ).fetchall())
        for table, columns in (
            ("ici_weekly_flows", "week_ended"), ("ici_etf_bond_weekly", "week_ended"),
            ("raw_fingerprints", "issuer, ticker, ext, run_date"),
            ("mbs_weights", "ticker, asof_date"), ("overlay_holdings", "ticker, asof_date"),
        ):
            keys[table] = set(con.execute(f"SELECT {columns} FROM {table}").fetchall())
    seen = root / SEEN
    mapping = json.loads(seen.read_text()) if seen.exists() else {}
    if not isinstance(mapping, dict) or not all(isinstance(v, str) for v in mapping.values()):
        raise ValueError("Invalid Vanguard state")
    keys["Vanguard"] = set(mapping)
    latest = max(day for _, day in daily)
    print(f"fund_daily: {len(daily)} rows through {latest}")
    return keys, latest.isoformat()


def restore(temp):
    names = versions()
    name = names[-1] if names else LEGACY
    release("download", "--pattern", name, "--dir", str(temp))
    baseline = temp / "baseline"
    unpack(temp / name, baseline)
    _, latest = inspect_state(baseline)
    if DATABASE.exists() or SEEN.exists() or Path(f"{DATABASE}.wal").exists():
        raise RuntimeError("Refusing to overwrite existing working state")
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    for rel in (DATABASE, SEEN):
        if (baseline / rel).exists():
            shutil.copyfile(baseline / rel, rel)
    (temp / "restored-name").write_text(name)
    published = json.loads(SNAPSHOT.read_text())["coverage"]["latest_fund_daily_asof_date"]
    print(f"Restored {name}. Published observations through {published}")
    if published and latest < published:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("refill=true", file=out)


def save(temp):
    before, _ = inspect_state(temp / "baseline")
    after, _ = inspect_state(Path.cwd())
    for table, original in before.items():
        lost = original - after[table]
        if lost:
            raise ValueError(f"Refusing checkpoint: lost {len(lost)} keys from {table}")
    archive = temp / "candidate.tar.gz"
    with tarfile.open(archive, "x:gz") as tar:
        for rel in (DATABASE, SEEN):
            if rel.is_file():
                tar.add(rel, recursive=False)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    name = f"state-{stamp}-{run}-{digest(archive)}.tar.gz"
    archive = archive.rename(temp / name)
    names = versions()
    if (names[-1] if names else LEGACY) != (temp / "restored-name").read_text():
        raise RuntimeError("Release advanced since restore")
    if names and name <= names[-1]:
        raise RuntimeError("Checkpoint timestamp did not advance")
    release("upload", str(archive))
    with TemporaryDirectory(dir=temp) as folder:
        release("download", "--pattern", name, "--dir", folder)
        unpack(Path(folder) / name, Path(folder))
        if inspect_state(Path(folder))[0] != after:
            raise ValueError("Checkpoint readback failed")
    marker = temp / (name + ".ok")
    marker.write_text(name + "\n")
    release("upload", str(marker))
    print(f"Verified {name}")
    # Keep every attempt for 14 distinct UTC dates. Never prune legacy assets.
    days = sorted({n[6:16] for n in [*names, name]})
    for old in names:
        if old[6:16] in days[:-14]:
            release("delete-asset", old + ".ok", "--yes")
            release("delete-asset", old, "--yes")


def check_snapshot(previous, current):
    for section, key in (("coverage", "latest_fund_daily_asof_date"), ("flows", "history_end")):
        new = current[section].get(key)
        if not new or new < (previous[section].get(key) or ""):
            raise ValueError(f"Empty or regressing {key}. Retaining published snapshot.")


if __name__ == "__main__":
    if sys.argv[1] == "check-snapshot":
        prior = subprocess.check_output(["git", "show", f"HEAD:{SNAPSHOT}"])
        check_snapshot(json.loads(prior), json.loads(SNAPSHOT.read_text()))
    else:
        {"restore": restore, "save": save}[sys.argv[1]](Path(os.environ["RUNNER_TEMP"]))
