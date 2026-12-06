"""Keep a database's provenance YAML (docs/database-provenance.md) from the pipeline itself.

Each pipeline entry point runs inside recorded(): its command, times and exit code are appended to
<stem>_provenance.yaml beside the database it writes, and the first one creates the file with what the
code can observe (commit, environment, schema, model). finalize() checkpoints, checks and hashes the
finished database into the output section and closes the record. What only a person knows (purpose,
inputs, processing, validation, comments) is marked TODO for them.

    python src/utilities/provenance.py finalize --db data/posts.db
"""
import argparse
import hashlib
import os
import platform
import shlex
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("PATIENTPUNK_DATA") or ROOT.parent / "PatientPunk_data")
TODO = "TODO: fill in (docs/database-provenance.md)"


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def named(path: Path) -> str:
    """A path from a named root, "data:..." or "repo:...", never a machine-local absolute path."""
    path = path.resolve()
    for name, root in (("data", DATA), ("repo", ROOT)):
        if path.is_relative_to(root.resolve()):
            relative = path.relative_to(root.resolve()).as_posix()
            return f"{name}:{'' if relative == '.' else relative}"
    return f"other:{path.name}"  # outside both roots: its folders would name the machine


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _yaml_path(db: Path) -> Path:
    return db.with_name(f"{db.stem}_provenance.yaml")


def _new_record(db: Path, commit: str) -> dict:
    from utilities import LLM_PROVIDER, MODEL_FAST, MODEL_STRONG, git_is_dirty

    repository = _git("remote", "get-url", "origin").removesuffix(".git")
    return {
        "schema_version": 1, "record_kind": "database_provenance", "record_method": "contemporaneous",
        "database": {"filename": db.name, "purpose": TODO, "run_id": f"{db.stem}-{_now()[:10]}", "status": "running",
                     "started_utc": _now(), "completed_utc": None, "supersedes": None},
        "code": {"repository": repository, "branch": _git("rev-parse", "--abbrev-ref", "HEAD"), "commit_sha": commit,
                 "commit_url": f"{repository}/commit/{commit}",
                 "commit_on_github": bool(_git("branch", "--remotes", "--contains", commit)),  # as this clone last fetched
                 "working_tree": {True: "dirty", False: "clean"}.get(git_is_dirty(), "unknown"),
                 "code_outside_commit": []},
        "environment": {"os": platform.platform(), "runtime": f"Python {platform.python_version()}",
                        "dependency_lockfile": f"repo:uv.lock, SHA-256 {_sha256(ROOT / 'uv.lock')}",
                        "schema": f"repo:schema.sql, SHA-256 {_sha256(ROOT / 'schema.sql')}",
                        "model": {"provider": LLM_PROVIDER, "fast": MODEL_FAST, "strong": MODEL_STRONG},
                        "nonsecret_overrides": []},
        "inputs": TODO, "processing": TODO, "commands": [], "output": None, "validation": {"checks": TODO},
        "publication": {"status": "local", "s3_uri": None, "s3_version_id": None, "uploaded_utc": None,
                        "downloaded_sha256_matches": None, "catalog_copy_uri": None, "catalog_verified_utc": None},
        "comments": [],
    }


def _load(db: Path, commit: str = "") -> dict:
    path = _yaml_path(db)
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else _new_record(db, commit)


def _save(db: Path, record: dict) -> None:
    _yaml_path(db).write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")


def _arg(arg: str) -> str:
    """An argument as recorded: a path from a named root, anything else as given."""
    return named(Path(arg)) if ("/" in arg or "\\" in arg) and Path(arg).parent.exists() else arg


def record_command(db: Path, stage: str, started: str, exit_code: int) -> None:
    """Append the running command to the database's YAML. A failed or interrupted command marks the
    record so until the next one; a resumed run appends its own command."""
    from utilities import get_git_commit

    commit = get_git_commit()
    record = _load(db, commit)
    record["commands"].append({
        "stage": stage, "cwd": named(Path.cwd()), "command": shlex.join(["python", *map(_arg, sys.argv)]),
        "shell": Path(os.environ.get("SHELL") or os.environ.get("COMSPEC") or "unknown").name,
        "started_utc": started, "ended_utc": _now(), "exit_code": exit_code, "commit": commit, "log": None})
    record["database"]["status"] = {0: "running", 130: "interrupted"}.get(exit_code, "failed")
    _save(db, record)


@contextmanager
def recorded(stage: str) -> Iterator[None]:
    """Record this process's command in the YAML of the database its --db or --output-db names. A
    --dry-run, or a run with no database (--help), changes no database and isn't recorded."""
    argv = sys.argv[1:]
    db = next((argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg in ("--db", "--output-db")), None)
    if db is None or "--dry-run" in argv:
        yield
        return
    started, exit_code = _now(), 1
    try:
        yield
        exit_code = 0
    except SystemExit as exc:
        exit_code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
        raise
    except KeyboardInterrupt:
        exit_code = 130
        raise
    finally:
        record_command(Path(db), stage, started, exit_code)


def finalize(db: Path) -> dict:
    """Checkpoint, check and hash the finished database into its YAML's output, and close the record
    as completed. Run it after the last writer has exited; a later write makes a new snapshot."""
    record = _load(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [name for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {table: conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}
        runs = [run for (run,) in conn.execute("SELECT run_id FROM extraction_runs ORDER BY run_id")] if "extraction_runs" in tables else []
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    left = [p.name for p in (db.with_name(f"{db.name}-wal"), db.with_name(f"{db.name}-journal")) if p.exists() and p.stat().st_size]
    if integrity != "ok" or left:
        raise RuntimeError(f"{db.name} isn't final: integrity_check {integrity!r}, unmerged {left or 'none'}")
    record["output"] = {"location": named(db), "sha256": _sha256(db), "bytes": db.stat().st_size, "wal_checkpointed": True,
                        "sqlite_integrity_check": integrity, "schema_version": version, "table_row_counts": counts,
                        "extraction_run_ids": runs}
    record["database"].update(status="completed", completed_utc=_now())
    _save(db, record)
    return record["output"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Close a database's provenance YAML once its last run has finished.")
    parser.add_argument("action", choices=["finalize"])
    parser.add_argument("--db", required=True, type=Path)
    args = parser.parse_args()
    output = finalize(args.db)
    print(f"{_yaml_path(args.db).name}: completed, SHA-256 {output['sha256']}, {output['bytes']:,} bytes")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    main()
