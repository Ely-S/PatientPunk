"""A database's provenance YAML is kept by the pipeline's entry points (docs/database-provenance.md)."""
import hashlib
import sqlite3
import sys
from contextlib import closing

import pytest
import yaml

from utilities import provenance


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATIENTPUNK_DATA", str(tmp_path))
    path = tmp_path / "study" / "posts.db"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((provenance.ROOT / "schema.sql").read_text(encoding="utf-8"))
    return path


def run(monkeypatch, db_path, *extra, fail=None, db_arg="--db"):
    monkeypatch.setattr(sys, "argv", ["src/extract_demographics_conditions.py", db_arg, str(db_path), *extra])
    with provenance.recorded("demographics"):
        provenance.writes(db_path)  # as main() does once it has parsed its arguments
        assert record(db_path)["commands"][-1]["exit_code"] is None  # recorded before it runs
        if fail:
            raise fail


def record(db_path):
    return yaml.safe_load(db_path.with_name("posts_provenance.yaml").read_text(encoding="utf-8"))


def test_each_run_appends_its_command_with_paths_from_named_roots(db_path, monkeypatch):
    run(monkeypatch, db_path)
    with pytest.raises(SystemExit):
        run(monkeypatch, db_path, "--limit", "5", fail=SystemExit(2))
    monkeypatch.setattr(sys, "argv", ["src/extract_demographics_conditions.py", f"--db={db_path}", "--limit", "1"])
    with pytest.raises(KeyboardInterrupt), provenance.recorded("demographics"):
        provenance.writes(db_path)
        raise KeyboardInterrupt
    kept = record(db_path)
    assert [(command["command"], command["exit_code"]) for command in kept["commands"]] == [
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db", 0),
        ("python repo:src/extract_demographics_conditions.py --db data:study/posts.db --limit 5", 2),
        ("python repo:src/extract_demographics_conditions.py --db=data:study/posts.db --limit 1", 130)]
    assert kept["database"]["status"] == "interrupted"  # until the next command succeeds
    assert len(kept["code"]["commit_sha"]) == 40 and kept["comments"][0].startswith("TODO")
    assert (kept["inputs"], kept["processing"], kept["environment"]["config_and_prompts"]) == ([], {}, [])


def test_a_run_that_never_names_its_database_or_runs_outside_recorded_is_not_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["src/run_sentiment_pipeline.py", "--help"])
    with pytest.raises(SystemExit), provenance.recorded("treatment_sentiment"):
        raise SystemExit(0)  # argparse's --help exits before main() calls writes()
    provenance.writes(tmp_path / "x.db")  # a test or a notebook calling the pipeline
    assert not list(tmp_path.glob("*.yaml"))


def test_finalize_records_the_checked_database_and_closes_the_record(db_path, monkeypatch):
    run(monkeypatch, db_path)
    output = provenance.finalize(db_path)
    kept = record(db_path)
    assert kept["database"]["status"] == "completed" and kept["output"] == output
    assert output["sha256"] == hashlib.sha256(db_path.read_bytes()).hexdigest() and output["bytes"] == db_path.stat().st_size
    assert (output["location"], output["sqlite_integrity_check"], output["table_row_counts"]["posts"]) == (
        "data:study/posts.db", "ok", 0)


def test_finalize_refuses_a_database_with_unmerged_writes(db_path, monkeypatch):
    run(monkeypatch, db_path)
    with closing(sqlite3.connect(db_path)) as writer, closing(sqlite3.connect(db_path)) as reader:
        writer.execute("INSERT INTO users VALUES ('u', 'test', 0)")
        writer.commit()
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM users").fetchone()  # an open read keeps the WAL from being merged
        writer.execute("INSERT INTO users VALUES ('v', 'test', 0)")
        writer.commit()
        with pytest.raises(RuntimeError, match="isn't final"):
            provenance.finalize(db_path)
    assert record(db_path)["database"]["status"] == "running"


def test_a_finalized_database_takes_no_more_runs_and_isnt_finalized_again(db_path, monkeypatch):
    run(monkeypatch, db_path, db_arg="--output-db")
    provenance.finalize(db_path)
    with pytest.raises(SystemExit, match="finalized snapshot"):
        run(monkeypatch, db_path)
    with pytest.raises(SystemExit, match="finalized snapshot"):
        run(monkeypatch, db_path, "--dry-run")  # a step may add missing tables before it plans
    with pytest.raises(RuntimeError, match="completed"):
        provenance.finalize(db_path)


def test_finalize_refuses_a_failed_record_a_missing_record_and_a_missing_database(db_path, monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="No posts_provenance.yaml"):
        provenance.finalize(db_path)
    with pytest.raises(SystemExit):
        run(monkeypatch, db_path, fail=SystemExit(1))
    with pytest.raises(RuntimeError, match="failed"):
        provenance.finalize(db_path)
    gone = tmp_path / "study" / "typo.db"
    gone.with_name("typo_provenance.yaml").write_text(db_path.with_name("posts_provenance.yaml").read_text(encoding="utf-8")
                                                       .replace("status: failed", "status: running"), encoding="utf-8")
    with pytest.raises(sqlite3.OperationalError):
        provenance.finalize(gone)
    assert not gone.exists()


def test_a_killed_command_is_closed_by_the_next_and_the_record_can_still_be_finalized(db_path, monkeypatch):
    run(monkeypatch, db_path)
    kept = record(db_path)
    kept["commands"][0].update(exit_code=None, ended_utc=None)  # the process died before writing its outcome
    db_path.with_name("posts_provenance.yaml").write_text(yaml.safe_dump(kept, sort_keys=False), encoding="utf-8")
    run(monkeypatch, db_path)
    assert str(record(db_path)["commands"][0]["exit_code"]).startswith("unknown")
    assert provenance.finalize(db_path)["sqlite_integrity_check"] == "ok"


def test_the_repository_url_never_keeps_credentials(db_path, monkeypatch):
    remote = {"remote": "https://x-access-token:SECRET@github.com/Ely-S/PatientPunk.git"}
    git = provenance._git
    monkeypatch.setattr(provenance, "_git", lambda *args: remote.get(args[0]) or git(*args))
    run(monkeypatch, db_path)
    assert record(db_path)["code"]["repository"] == "https://github.com/Ely-S/PatientPunk"
    assert isinstance(record(db_path)["code"]["code_outside_commit"], list)
    assert "&id" not in db_path.with_name("posts_provenance.yaml").read_text(encoding="utf-8")  # no YAML aliases
