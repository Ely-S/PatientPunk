"""Keep a database's provenance YAML (docs/database-provenance.md) from the pipeline itself.

Each pipeline entry point runs inside recorded(): its command is appended to <stem>_provenance.yaml
beside the database it writes before it runs, and its end and exit code after. The first one creates
the file with what the code can observe (commit, environment, schema, model). finalize() checkpoints,
checks and hashes the finished database into the output section and closes the record. What only a
person knows (purpose, inputs, processing, validation, comments) is marked TODO for them.

    python src/utilities/provenance.py finalize --db data/posts.db
"""
import argparse
import hashlib
import os
import platform
import re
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

    remote = re.sub(r"^(?:ssh://)?git@([^:/]+)[:/]", r"https://\1/", _git("remote", "get-url", "origin").removesuffix(".git"))
    repository = re.sub(r"(?<=://)[^@/]*@", "", remote)  # never the credentials a remote URL may embed
    return {
        "schema_version": 1, "record_kind": "database_provenance", "record_method": "contemporaneous",
        "database": {"filename": db.name, "purpose": TODO, "run_id": f"{db.stem}-{_now()[:10]}", "status": "running",
                     "started_utc": _now(), "completed_utc": None, "supersedes": None},
        "code": {"repository": repository, "branch": _git("rev-parse", "--abbrev-ref", "HEAD"), "commit_sha": commit,
                 "commit_url": f"{repository}/commit/{commit}",
                 "commit_on_github": bool(_git("branch", "--remotes", "--contains", commit)),  # as this clone last fetched
                 "working_tree": {True: "dirty", False: "clean"}.get(git_is_dirty(), "unknown"),
                 "code_outside_commit": TODO},  # each command lists its changed_files; add files outside Git
        "environment": {"os": platform.platform(), "runtime": f"Python {platform.python_version()}",
                        "dependency_lockfile": f"repo:uv.lock, SHA-256 {_sha256(ROOT / 'uv.lock')}",
                        "schema": f"repo:schema.sql, SHA-256 {_sha256(ROOT / 'schema.sql')}",
                        "model": {"provider": LLM_PROVIDER, "fast": MODEL_FAST, "strong": MODEL_STRONG},
                        "nonsecret_overrides": TODO},
        "inputs": TODO, "processing": TODO, "commands": [], "output": None, "validation": {"checks": TODO},
        "publication": {"status": "local", "s3_uri": None, "s3_version_id": None, "uploaded_utc": None,
                        "downloaded_sha256_matches": None, "catalog_copy_uri": None, "catalog_verified_utc": None},
        "comments": [],
    }


def _load(db: Path, commit: str = "") -> dict:
    path = _yaml_path(db)
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else _new_record(db, commit)


def _save(db: Path, record: dict) -> None:
    """Write through a temporary file, so an interrupted write never leaves half a YAML."""
    tmp = _yaml_path(db).with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    tmp.replace(_yaml_path(db))


def _arg(arg: str) -> str:
    """An argument as recorded: a path from a named root, anything else as given."""
    if arg.startswith("--") and "=" in arg:
        option, value = arg.split("=", 1)
        return f"{option}={_arg(value)}"
    return named(Path(arg)) if ("/" in arg or "\\" in arg) and Path(arg).parent.exists() else arg


def _changed_files() -> list[dict]:
    """The tracked files that differ from the commit, with their SHA-256: the code the commit lacks."""
    return [{"path": f"repo:{name}", "sha256": _sha256(ROOT / name) if (ROOT / name).exists() else "deleted"}
            for name in _git("diff", "--name-only", "HEAD").splitlines()]


def _database_arg() -> tuple[Path | None, bool]:
    """(the database this command writes, whether it is a dry run), read from sys.argv as argparse
    reads it ("--db=x.db" counts too). Arguments it can't read are left to main() to refuse."""
    # No abbreviations: "--output" is run_sentiment_pipeline's --output-dir, not --output-db.
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False, allow_abbrev=False)
    parser.add_argument("--db", "--output-db", dest="db", type=Path)
    parser.add_argument("--dry-run", "-h", "--help", dest="dry_run", action="store_true")  # help writes nothing either
    try:
        known, _ = parser.parse_known_args(sys.argv[1:])
    except (argparse.ArgumentError, SystemExit):
        return None, False
    return known.db, known.dry_run


@contextmanager
def recorded(stage: str) -> Iterator[None]:
    """Record this process's command in the YAML of the database it writes (--db or --output-db):
    before it runs, then with its outcome. A --dry-run, or a run with no database (--help), isn't
    recorded. A completed record is a frozen snapshot, so any run on its database is refused, a dry
    run included: a step may add missing tables before it plans."""
    db, dry_run = _database_arg()
    if db is not None and _yaml_path(db).exists() and _load(db)["database"]["status"] == "completed":
        raise SystemExit(f"{db.name} is a finalized snapshot: write to a copy under a new name, whose YAML supersedes it")
    if db is None or dry_run:
        yield
        return
    from utilities import (
        LLM_PROVIDER,
        MODEL_FAST,
        MODEL_STRONG,
        get_git_commit,
        git_is_dirty,
    )

    commit = get_git_commit()
    record = _load(db, commit)
    command = {"stage": stage, "cwd": named(Path.cwd()), "command": shlex.join(["python", *map(_arg, sys.argv)]),
               "shell": Path(os.environ.get("SHELL") or "unknown").name,  # COMSPEC names cmd.exe even under PowerShell
               "started_utc": _now(), "ended_utc": None, "exit_code": None, "commit": commit,
               "model": {"provider": LLM_PROVIDER, "fast": MODEL_FAST, "strong": MODEL_STRONG},
               "working_tree": {True: "dirty", False: "clean"}.get(git_is_dirty(), "unknown"),
               "changed_files": _changed_files(), "log": None}
    for dead in (c for c in record["commands"] if c["exit_code"] is None):  # killed before its outcome was written
        dead["exit_code"] = "unknown: the process ended without recording one"
    record["commands"].append(command)
    record["database"]["status"] = "running"
    _save(db, record)
    exit_code = 1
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
        try:  # a failure here must not hide the command's own error
            record = _load(db)
            ran = next(c for c in reversed(record["commands"])
                       if c["started_utc"] == command["started_utc"] and c["command"] == command["command"])
            ran.update(ended_utc=_now(), exit_code=exit_code)
            record["database"]["status"] = {0: "running", 130: "interrupted"}.get(exit_code, "failed")
            _save(db, record)
        except Exception as exc:
            if exit_code == 0:
                raise
            print(f"provenance: couldn't record this command's outcome: {exc!r}", file=sys.stderr)


def finalize(db: Path) -> dict:
    """Checkpoint, check and hash the finished database into its YAML's output, and close the record
    as completed. Run it after the last writer has exited; a later write makes a new snapshot. Only a
    running record whose commands all finished is closed: a failed run is closed by hand, as failed."""
    if not _yaml_path(db).exists():
        raise RuntimeError(f"No {_yaml_path(db).name}: no pipeline command was recorded writing {db.name}")
    record = _load(db)
    unfinished = [c["stage"] for c in record["commands"] if c["exit_code"] is None]
    if record["database"]["status"] != "running" or unfinished:
        raise RuntimeError(f"{db.name}'s record is {record['database']['status']}, unfinished commands "
                           f"{unfinished or 'none'}: only a running record whose commands all finished is finalized")
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=rw", uri=True)) as conn:  # never creates a database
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
