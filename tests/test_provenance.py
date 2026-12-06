"""A database's provenance YAML is kept by the pipeline's entry points (docs/database-provenance.md)."""
import hashlib
import sqlite3
import sys
from contextlib import closing

import pytest
import yaml

from utilities import provenance


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, "DATA", tmp_path)
    path = tmp_path / "study" / "posts.db"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((provenance.ROOT / "schema.sql").read_text(encoding="utf-8"))
    return path


def run(monkeypatch, db, *extra, fail=None):
    monkeypatch.setattr(sys, "argv", ["src/extract_demographics_conditions.py", "--db", str(db), *extra])
    with provenance.recorded("demographics"):
        if fail:
            raise fail


def record(db):
    return yaml.safe_load(db.with_name("posts_provenance.yaml").read_text(encoding="utf-8"))


def test_each_run_appends_its_command_with_paths_from_named_roots(db, monkeypatch):
    run(monkeypatch, db)
    with pytest.raises(SystemExit):
        run(monkeypatch, db, "--limit", "5", fail=SystemExit(2))
    kept = record(db)
    assert [(c["command"], c["exit_code"]) for c in kept["commands"]] == [
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db", 0),
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db --limit 5", 2)]
    assert kept["database"]["status"] == "failed"  # until the next command succeeds
    assert len(kept["code"]["commit_sha"]) == 40 and kept["database"]["purpose"].startswith("TODO")


@pytest.mark.parametrize("argv", [["--db", "x.db", "--dry-run"], ["--help"]])
def test_a_dry_run_or_a_run_without_a_database_is_not_recorded(tmp_path, monkeypatch, argv):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["src/run_sentiment_pipeline.py", *argv])
    with provenance.recorded("treatments"):
        pass
    assert not list(tmp_path.glob("*.yaml"))


def test_finalize_records_the_checked_database_and_closes_the_record(db, monkeypatch):
    run(monkeypatch, db)
    output = provenance.finalize(db)
    kept = record(db)
    assert kept["database"]["status"] == "completed" and kept["output"] == output
    assert output["sha256"] == hashlib.sha256(db.read_bytes()).hexdigest() and output["bytes"] == db.stat().st_size
    assert (output["location"], output["sqlite_integrity_check"], output["table_row_counts"]["posts"]) == (
        "data:study/posts.db", "ok", 0)


def test_finalize_refuses_a_database_with_unmerged_writes(db, monkeypatch):
    run(monkeypatch, db)
    with closing(sqlite3.connect(db)) as writer, closing(sqlite3.connect(db)) as reader:
        writer.execute("INSERT INTO users VALUES ('u', 'test', 0)")
        writer.commit()
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM users").fetchone()  # an open read keeps the WAL from being merged
        writer.execute("INSERT INTO users VALUES ('v', 'test', 0)")
        writer.commit()
        with pytest.raises(RuntimeError, match="isn't final"):
            provenance.finalize(db)
    assert record(db)["database"]["status"] == "running"
