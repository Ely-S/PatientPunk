#!/usr/bin/env python3
"""Import Reddit posts JSON into SQLite. This populates the users and posts tables."""
import argparse
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple


class UserRow(NamedTuple):
    user_id: str
    source_subreddit: str | None
    scraped_at: int


class PostRow(NamedTuple):
    post_id: str
    title: str | None
    parent_id: str | None
    user_id: str
    body_text: str
    flair: str | None
    post_date: int | None
    scraped_at: int
    url: str | None  # the post or comment on Reddit, kept in posts.metadata only with its username: it names the author


log = logging.getLogger(__name__)

# Posts and comments with no author (deleted or removed accounts) are stored under this user.
# It is thread context, never a patient: readers that profile or count patients skip it.
DELETED_USER_ID = "deleted"


def to_epoch(ts: str | int | None) -> int | None:
    if ts is None:
        return None
    if isinstance(ts, int):
        return ts
    try:
        return int(datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp())
    except (ValueError, TypeError):
        return None


def strip_reddit_prefix(reddit_id: str | None) -> str | None:
    """Strip Reddit's `t1_` (comment) or `t3_` (submission) kind prefix."""
    if reddit_id is None:
        return None
    if reddit_id.startswith(("t1_", "t3_")):
        return reddit_id[3:]
    return reddit_id


def align_parent_id(parent_id: str | None, prefixed: dict[str, bool]) -> str | None:
    """Put a comment's parent_id in the same form as the corpus's own ids.

    `prefixed` maps "t3"/"t1" to whether ids of that kind carry their prefix.
    A producer can differ between the two, and parent_id names which it points at.
    """
    if parent_id is None:
        return None
    if not parent_id.startswith(("t1_", "t3_")):
        # A bare parent names no kind, so it can only match an all-bare corpus.
        return None if any(prefixed.values()) else parent_id
    return parent_id if prefixed[parent_id[:2]] else strip_reddit_prefix(parent_id)


def extract_subreddit(url: str | None) -> str:
    if url and "/r/" in url:
        return url.split("/r/")[1].split("/")[0]
    return None


def import_reddit_posts(conn: sqlite3.Connection, input_path: Path, subreddit: str | None = None) -> int:
    """Import subreddit_posts.json into users + posts tables. Returns the number of rows skipped."""
    data = json.loads(input_path.read_text(encoding="utf-8"))
    now = int(datetime.now(timezone.utc).timestamp())

    users: list[UserRow] = []
    posts: list[PostRow] = []
    seen_users: set[str] = set()

    # Read the id convention off the corpus, per kind. A single flag off post_id
    # alone mis-aligns comment parents in a corpus that prefixes only one of them.
    prefixed = {
        "t3": any(str(p.get("post_id", "")).startswith(("t1_", "t3_")) for p in data),
        "t1": any(str(c.get("comment_id", "")).startswith(("t1_", "t3_"))
                  for p in data for c in p.get("comments", [])),
    }

    usernames: dict[str, str] = {}  # only from a corpus made with --keep-usernames

    def add_user(author: str, sub: str, username: str | None) -> None:
        if author not in seen_users:
            seen_users.add(author)
            users.append(UserRow(author, sub, now))
        if username and author != DELETED_USER_ID:
            usernames[author] = username

    for post in data:
        author = post.get("author_hash") or DELETED_USER_ID
        sub = subreddit or extract_subreddit(post.get("url"))

        add_user(author, sub, post.get("author"))
        posts.append(PostRow(
            post_id=post["post_id"], title=post.get("title"), parent_id=None,
            user_id=author, body_text=post.get("body") or "",
            flair=post.get("flair"), post_date=to_epoch(post.get("created_utc")),
            scraped_at=now, url=post.get("url") if "author" in post else None,
        ))
        for comment in post.get("comments", []):
            c_author = comment.get("author_hash") or DELETED_USER_ID
            add_user(c_author, sub, comment.get("author"))
            posts.append(PostRow(
                post_id=comment["comment_id"], title=None,
                parent_id=align_parent_id(comment.get("parent_id"), prefixed),
                user_id=c_author,
                body_text=comment.get("body") or "", flair=None,
                post_date=to_epoch(comment.get("created_utc")), scraped_at=now,
                # A comment's own link: its post's plus the comment id. Its thread can't be found from
                # parent_id once a parent falls outside the corpus.
                url=(f"{post['url'].rstrip('/')}/{strip_reddit_prefix(comment['comment_id'])}/"
                     if post.get("url") and "author" in comment else None),
            ))

    if usernames:
        from patientpunk.db import apply_schema

        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        apply_schema(conn)  # usernames is missing from a database built before it; this turns foreign keys on
        conn.execute(f"PRAGMA foreign_keys = {foreign_keys}")  # the dangling-parent cleanup below needs them as they were
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO users (user_id, source_subreddit, scraped_at) VALUES (?, ?, ?)",
            users,
        )
        if usernames:  # an older database has no usernames table, and doesn't need one without them
            conn.executemany("INSERT OR IGNORE INTO usernames VALUES (?, ?)", usernames.items())
        # Only a repeated post_id is skipped; any other constraint failure raises instead of dropping the row.
        inserted = conn.executemany(
            "INSERT INTO posts (post_id, title, parent_id, user_id, body_text, flair, post_date, scraped_at, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, CASE WHEN ? IS NULL THEN NULL ELSE json_object('url', ?) END) "
            "ON CONFLICT(post_id) DO NOTHING",
            [(*row[:-1], row.url, row.url) for row in posts],
        ).rowcount
        # Clean dangling parent_ids in SQL
        conn.execute(
            "UPDATE posts SET parent_id = NULL "
            "WHERE parent_id IS NOT NULL AND parent_id NOT IN (SELECT post_id FROM posts)"
        )

    n = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    skipped = len(posts) - inserted
    log.info(f"Imported {len(users)} users, {n} posts/comments. "
             f"Skipped {skipped} rows whose post_id was already in the database or repeated in the input.")
    return skipped


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Import Reddit posts into SQLite")
    parser.add_argument("--reddit-posts", required=True)
    parser.add_argument("--output-db", required=True)
    parser.add_argument("--subreddit")
    args = parser.parse_args()

    from utilities.db import open_db  # here, so importing DELETED_USER_ID loads no LLM config
    with closing(open_db(Path(args.output_db))) as conn:
        import_reddit_posts(conn, Path(args.reddit_posts), args.subreddit)


if __name__ == "__main__":
    main()
