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


def run(monkeypatch, db, *extra, fail=None, db_arg="--db"):
    monkeypatch.setattr(sys, "argv", ["src/extract_demographics_conditions.py", db_arg, str(db), *extra])
    with provenance.recorded("demographics"):
        assert record(db)["commands"][-1]["exit_code"] is None  # recorded before it runs
        if fail:
            raise fail


def record(db):
    return yaml.safe_load(db.with_name("posts_provenance.yaml").read_text(encoding="utf-8"))


def test_each_run_appends_its_command_with_paths_from_named_roots(db, monkeypatch):
    run(monkeypatch, db)
    with pytest.raises(SystemExit):
        run(monkeypatch, db, "--limit", "5", fail=SystemExit(2))
    monkeypatch.setattr(sys, "argv", ["src/extract_demographics_conditions.py", f"--db={db}", "--limit", "1"])
    with pytest.raises(KeyboardInterrupt), provenance.recorded("demographics"):
        raise KeyboardInterrupt
    kept = record(db)
    assert [(c["command"], c["exit_code"]) for c in kept["commands"]] == [
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db", 0),
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db --limit 5", 2),
        ("python repo:src/extract_demographics_conditions.py --db=data:study/posts.db --limit 1", 130)]
    assert kept["database"]["status"] == "interrupted"  # until the next command succeeds
    assert len(kept["code"]["commit_sha"]) == 40 and kept["database"]["purpose"].startswith("TODO")


@pytest.mark.parametrize("argv", [["--db", "x.db", "--dry-run"], ["--db=x.db", "--dry-run"], ["--help"]])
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


def test_a_finalized_database_takes_no_more_runs_and_isnt_finalized_again(db, monkeypatch):
    run(monkeypatch, db, db_arg="--output-db")
    provenance.finalize(db)
    with pytest.raises(SystemExit, match="finalized snapshot"):
        run(monkeypatch, db)
    with pytest.raises(SystemExit, match="finalized snapshot"):
        run(monkeypatch, db, "--dry-run")  # a step may add missing tables before it plans
    with pytest.raises(RuntimeError, match="completed"):
        provenance.finalize(db)


def test_finalize_refuses_a_failed_record_a_missing_record_and_a_missing_database(db, monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="No posts_provenance.yaml"):
        provenance.finalize(db)
    with pytest.raises(SystemExit):
        run(monkeypatch, db, fail=SystemExit(1))
    with pytest.raises(RuntimeError, match="failed"):
        provenance.finalize(db)
    gone = tmp_path / "study" / "typo.db"
    gone.with_name("typo_provenance.yaml").write_text(db.with_name("posts_provenance.yaml").read_text(encoding="utf-8")
                                                       .replace("status: failed", "status: running"), encoding="utf-8")
    with pytest.raises(sqlite3.OperationalError):
        provenance.finalize(gone)
    assert not gone.exists()


def test_an_abbreviated_option_or_help_isnt_taken_for_the_database(db, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["src/run_sentiment_pipeline.py", "--db", str(db), "--output", "outs"])
    assert provenance._database_arg() == (db, False)  # --output is --output-dir there, not --output-db
    monkeypatch.setattr(sys, "argv", ["src/run_dose_pipeline.py", "--db", str(db), "--help"])
    assert provenance._database_arg() == (db, True)


def test_a_killed_command_is_closed_by_the_next_and_the_record_can_still_be_finalized(db, monkeypatch):
    run(monkeypatch, db)
    kept = record(db)
    kept["commands"][0].update(exit_code=None, ended_utc=None)  # the process died before writing its outcome
    db.with_name("posts_provenance.yaml").write_text(yaml.safe_dump(kept, sort_keys=False), encoding="utf-8")
    run(monkeypatch, db)
    assert str(record(db)["commands"][0]["exit_code"]).startswith("unknown")
    assert provenance.finalize(db)["sqlite_integrity_check"] == "ok"


def test_the_repository_url_never_keeps_credentials(db, monkeypatch):
    remote = {"remote": "https://x-access-token:SECRET@github.com/Ely-S/PatientPunk.git"}
    git = provenance._git
    monkeypatch.setattr(provenance, "_git", lambda *args: remote.get(args[0]) or git(*args))
    run(monkeypatch, db)
    assert record(db)["code"]["repository"] == "https://github.com/Ely-S/PatientPunk"
    assert isinstance(record(db)["commands"][0]["changed_files"], list)
