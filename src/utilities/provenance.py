"""Keep a database's provenance YAML (docs/database-provenance.md) from the pipeline itself.

Each pipeline entry point runs main() inside recorded(stage). Once main() has parsed its arguments it
calls writes(db_path) with the database it writes, which appends its command to <stem>_provenance.yaml beside
it before the run starts; recorded() adds the command's end and exit code. The first command creates the
file with what the code can observe (code, environment, model). finalize() checkpoints, checks and hashes
the finished database into the output section and closes the record. What only a person knows (purpose,
inputs, processing, validation) is left in the doc's empty shapes, with a TODO in comments.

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml  # noqa: E402

from utilities import MODEL_FAST, MODEL_STRONG, ROOT, data_root, get_git_commit, git_is_dirty, log, run_settings  # noqa: E402

TODO = ("TODO: fill in database.purpose, inputs, processing, validation.checks, environment.config_and_prompts "
        "and environment.nonsecret_overrides, add files outside the repository to code.code_outside_commit, and "
        "add any command run outside the pipeline's entry points (docs/database-provenance.md)")
_run: dict = {}  # the entry point recorded() wraps: its stage, then its database and command once writes() names them


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def named(path: Path) -> str:
    """A path from a named root, "data:..." or "repo:...", never a machine-local absolute path."""
    path = path.resolve()
    for name, root in (("data", data_root()), ("repo", ROOT)):
        if path.is_relative_to(root.resolve()):
            relative = path.relative_to(root.resolve()).as_posix()
            return f"{name}:{'' if relative == '.' else relative}"
    return f"other:{path.name}"  # outside both roots: its folders would name the machine


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


_CODE = ("*.py", "*.sql", "*.toml", "*.lock")  # untracked code a run may have used; outputs are .json, .txt


def _file(name: str) -> dict:
    """A file outside the commit, with its SHA-256 when it can be read."""
    path = ROOT / name
    try:
        sha256 = _sha256(path) if path.is_file() else "deleted" if not path.exists() else "not a file"
    except OSError:
        sha256 = "unreadable"
    return {"path": f"repo:{name}", "sha256": sha256}


def _yaml_path(db_path: Path) -> Path:
    return db_path.with_name(f"{db_path.stem}_provenance.yaml")


def _code(commit: str) -> dict:
    """The doc's code section for a command run from ``commit``."""
    remote = re.sub(r"^(?:ssh://)?git@([^:/]+)[:/]", r"https://\1/", _git("remote", "get-url", "origin").removesuffix(".git"))
    repository = re.sub(r"(?<=://)[^@/]*@", "", remote)  # never the credentials a remote URL may embed
    return {"repository": repository, "branch": _git("rev-parse", "--abbrev-ref", "HEAD"), "commit_sha": commit,
            "commit_url": f"{repository}/commit/{commit}",
            "commit_on_github": bool(_git("branch", "--remotes", "--contains", commit)),  # as this clone last fetched
            "working_tree": {True: "dirty", False: "clean"}.get(git_is_dirty(), "unknown"),
            "code_outside_commit": [  # changed tracked files and untracked code; -z: names unquoted
                _file(name) for name in (_git("diff", "--name-only", "-z", "HEAD") + "\0"
                                         + _git("ls-files", "--others", "--exclude-standard", "-z", "--", *_CODE)
                                         ).split("\0") if name]}


def _new_record(db_path: Path, code: dict) -> dict:
    changed = {entry["path"] for entry in code["code_outside_commit"]}

    def linked(name: str) -> str:  # the commit's copy on GitHub, when it is there and the file here matches it
        on_github = code["commit_on_github"] and f"repo:{name}" not in changed
        where = f"{code['repository']}/blob/{code['commit_sha']}/{name}" if on_github else f"repo:{name}"
        return f"{where}, SHA-256 {_sha256(ROOT / name)}"

    return {
        "schema_version": 1, "record_kind": "database_provenance", "record_method": "contemporaneous",
        "database": {"filename": db_path.name, "purpose": None, "run_id": f"{db_path.stem}-{_now()[:10]}", "status": "running",
                     "started_utc": _now(), "completed_utc": None, "supersedes": None},
        "code": code,
        "environment": {"os": platform.platform(), "runtime": f"Python {platform.python_version()}",
                        "dependency_lockfile": linked("uv.lock"), "schema": linked("schema.sql"),
                        "config_and_prompts": [],
                        "model": {key: value for key, value in run_settings().items() if key != "git_dirty"}
                                 | {"model_fast": MODEL_FAST, "model_strong": MODEL_STRONG},  # git_dirty is code's
                        "nonsecret_overrides": []},
        "inputs": [], "processing": {}, "commands": [], "output": None, "validation": {"checks": []},
        "publication": {"status": "local", "s3_uri": None, "s3_version_id": None, "uploaded_utc": None,
                        "downloaded_sha256_matches": None, "catalog_copy_uri": None, "catalog_verified_utc": None},
        "comments": [TODO],
    }


def _load(db_path: Path) -> dict:
    return yaml.safe_load(_yaml_path(db_path).read_text(encoding="utf-8"))


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True  # write a shared list out in full each time: an alias would tie a person's edit to both


def _save(db_path: Path, record: dict) -> None:
    """Write through a temporary file, so an interrupted write never leaves half a YAML."""
    tmp = _yaml_path(db_path).with_suffix(".yaml.tmp")
    tmp.write_text(yaml.dump(record, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    tmp.replace(_yaml_path(db_path))


def _arg(arg: str) -> str:
    """An argument as recorded: a path from a named root, anything else as given."""
    if arg.startswith("--") and "=" in arg:
        option, value = arg.split("=", 1)
        return f"{option}={_arg(value)}"
    return named(Path(arg)) if ("/" in arg or "\\" in arg) and Path(arg).parent.exists() else arg


def writes(db_path: Path) -> None:
    """Called by an entry point once it has parsed its arguments, with the database it writes: records its
    command in that database's YAML before the run starts. Outside recorded() (a test, a notebook) it does
    nothing. A completed record is a frozen snapshot, so any run on its database is refused."""
    if "stage" not in _run:
        return
    exists = _yaml_path(db_path).exists()
    if exists and _load(db_path)["database"]["status"] == "completed":
        raise SystemExit(f"{db_path.name} is a finalized snapshot: write to a copy under a new name, whose YAML supersedes it")
    commit = get_git_commit()
    code = _code(commit)
    record = _load(db_path) if exists else _new_record(db_path, code)
    command = {"stage": _run["stage"], "cwd": named(Path.cwd()), "command": shlex.join(["python", *map(_arg, sys.argv)]),
               "shell": Path(os.environ.get("SHELL") or "unknown").name,  # COMSPEC names cmd.exe even under PowerShell
               "started_utc": _now(), "ended_utc": None, "exit_code": None, "log": None,
               # A later command may run other code than the first, which the record's code section describes.
               "commit": commit, "working_tree": code["working_tree"], "code_outside_commit": code["code_outside_commit"]}
    for dead in (command for command in record["commands"] if command["exit_code"] is None):  # killed before its outcome was written
        dead["exit_code"] = "unknown: the process ended without recording one"
    record["commands"].append(command)
    record["database"]["status"] = "running"
    _save(db_path, record)
    _run.update(db_path=db_path, command=command)


@contextmanager
def recorded(stage: str) -> Iterator[None]:
    """Run an entry point's main() so its command, once it names its database with writes(), is recorded with
    its outcome. ``stage`` is the run's extraction_type where it has one. A run that never calls writes()
    (--help, bad arguments) isn't recorded."""
    _run.clear()
    _run["stage"] = stage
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
        if "db_path" in _run:
            try:  # a failure here must not hide the command's own error
                record = _load(_run["db_path"])
                ran = next(command for command in reversed(record["commands"])
                           if command["started_utc"] == _run["command"]["started_utc"]
                           and command["command"] == _run["command"]["command"])
                ran.update(ended_utc=_now(), exit_code=exit_code)
                record["database"]["status"] = {0: "running", 130: "interrupted"}.get(exit_code, "failed")
                _save(_run["db_path"], record)
            except Exception as exc:
                if exit_code == 0:
                    raise
                log.warning("provenance: couldn't record this command's outcome: %r", exc)
        _run.clear()


def finalize(db_path: Path) -> dict:
    """Checkpoint, check and hash the finished database into its YAML's output, and close the record
    as completed. Run it after the last writer has exited; a later write makes a new snapshot. Only a
    running record whose commands all finished is closed: a failed run is closed by hand, as failed."""
    if not _yaml_path(db_path).exists():
        raise RuntimeError(f"No {_yaml_path(db_path).name}: no pipeline command was recorded writing {db_path.name}")
    record = _load(db_path)
    unfinished = [command["stage"] for command in record["commands"] if command["exit_code"] is None]
    if record["database"]["status"] != "running" or unfinished:
        raise RuntimeError(f"{db_path.name}'s record is {record['database']['status']}, unfinished commands "
                           f"{unfinished or 'none'}: only a running record whose commands all finished is finalized")
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True)) as conn:  # never creates a database
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [name for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {table: conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}
        runs = [run for (run,) in conn.execute("SELECT run_id FROM extraction_runs ORDER BY run_id")] if "extraction_runs" in tables else []
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    leftovers = (db_path.with_name(f"{db_path.name}-wal"), db_path.with_name(f"{db_path.name}-journal"))
    left = [leftover.name for leftover in leftovers if leftover.exists() and leftover.stat().st_size]
    if integrity != "ok" or left:
        raise RuntimeError(f"{db_path.name} isn't final: integrity_check {integrity!r}, unmerged {left or 'none'}")
    record["output"] = {"location": named(db_path), "sha256": _sha256(db_path), "bytes": db_path.stat().st_size, "wal_checkpointed": True,
                        "sqlite_integrity_check": integrity, "schema_version": version, "table_row_counts": counts,
                        "extraction_run_ids": runs}
    record["database"].update(status="completed", completed_utc=_now())
    _save(db_path, record)
    return record["output"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Close a database's provenance YAML once its last run has finished.")
    parser.add_argument("action", choices=["finalize"])
    parser.add_argument("--db", required=True, type=Path)
    args = parser.parse_args()
    output = finalize(args.db)
    print(f"{_yaml_path(args.db).name}: completed, SHA-256 {output['sha256']}, {output['bytes']:,} bytes")


if __name__ == "__main__":
    main()
