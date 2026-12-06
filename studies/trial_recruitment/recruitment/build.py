"""Build a community's recruitment database from its fetched corpus.

Imports the corpus, then runs the demographics step, the patient-role step and the treatment
pipeline. Each stage skips what an earlier run already did, so a stopped build is run again, not
started over, and a build after a later fetch reads only the new posts.
"""
import json
import sqlite3
from contextlib import closing
from importlib import resources
from pathlib import Path

from patientpunk.db import init_db

from extract_demographics_conditions import run_demographics
from import_posts import DELETED_USER_ID, import_reddit_posts
from recruitment import DATABASE, study_dir
from recruitment.patient_role import PROMPT, UNREAD_POSTS, run_patient_roles
from run_sentiment_pipeline import run_pipeline
from utilities import CANONICALIZED_MENTIONS, PipelineConfig, get_client

CORPUS = "corpus.json"


def open_database(db_path: Path) -> sqlite3.Connection:
    """The database with the pipeline's schema and the recruitment tables, created if missing."""
    conn = init_db(db_path)
    conn.executescript(resources.files("recruitment").joinpath("schema.sql").read_text(encoding="utf-8"))
    return conn


def _load_links(conn: sqlite3.Connection, corpus: list[dict]) -> None:
    """Each post's Reddit URL and its author's username, into posts.metadata. A comment's URL is
    its post's URL plus the comment id: its thread can't be found from parent_id once a parent
    falls outside the fetched window."""
    links = [(post["url"], post.get("author"), post["post_id"]) for post in corpus]
    links += [(f"{post['url']}{comment['comment_id'].removeprefix('t1_')}/", comment.get("author"), comment["comment_id"])
              for post in corpus for comment in post["comments"]]
    with conn:
        conn.executemany("UPDATE posts SET metadata = json_set(COALESCE(metadata, '{}'), '$.url', ?, '$.author', ?)"
                         " WHERE post_id = ?", links)


def _load_mentions(conn: sqlite3.Connection, mentions: list[dict]) -> None:
    """The treatments each post names itself (drugs_direct); one only inherited from the thread
    isn't the author's mention."""
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO treatment_mentions SELECT ?, id FROM treatment WHERE canonical_name = ?",
            [(entry["id"], drug) for entry in mentions for drug in entry["drugs_direct"]])


def plan(db_path: Path, conn: sqlite3.Connection) -> dict:
    """The posts each per-post stage would still read, with a rough input-token count (4 characters
    a token, prompt included). The treatment pipeline has no dry run, so its share is only named."""
    posts, chars = conn.execute(
        f"SELECT COUNT(*), SUM(LENGTH(COALESCE(p.title, '')) + LENGTH(p.body_text)) {UNREAD_POSTS}",
        (DELETED_USER_ID,)).fetchone()
    return {"demographics": run_demographics(db_path, dry_run=True),
            "patient_role": {"posts": posts, "approx_input_tokens": ((chars or 0) + posts * len(PROMPT)) // 4},
            "treatments": "not estimated: the treatment pipeline reads each post it hasn't read, ten to a call"}


def build(subreddit: str, dry_run: bool = False) -> dict:
    """Build (or finish building) the subreddit's database, or add a later fetch's new posts to
    it. With ``dry_run`` only import the corpus and return the plan, with no model call."""
    folder = study_dir(subreddit)
    db_path = folder / DATABASE
    with closing(open_database(db_path)) as conn:
        # A reply to a comment older than the fetched window has no parent row. The importer
        # clears such parents itself, which it can only reach with foreign keys off.
        conn.execute("PRAGMA foreign_keys = OFF")
        import_reddit_posts(conn, folder / CORPUS, subreddit)  # skips the posts it already has
        _load_links(conn, json.loads((folder / CORPUS).read_text(encoding="utf-8")))
        if dry_run:
            return plan(db_path, conn)
    counts = {"demographics": run_demographics(db_path)}
    with closing(open_database(db_path)) as conn:
        counts["patient_role"] = run_patient_roles(conn)
    treatments = PipelineConfig(client=get_client(), output_dir=folder / "treatments", db_path=db_path, limit=0)
    treatments.output_dir.mkdir(exist_ok=True)
    run_pipeline(treatments)
    with closing(open_database(db_path)) as conn:
        _load_mentions(conn, json.loads(treatments.path(CANONICALIZED_MENTIONS).read_text(encoding="utf-8")))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return counts
