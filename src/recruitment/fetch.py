"""Pull one subreddit's posts and comments for a time window from the Arctic Shift archive.

Two paged listings instead of one request per post, so a year of a mid-sized subreddit is a few
hundred requests. Returns the corpus shape import_posts reads, with every username hashed.
"""
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Scrapers"))
from db_to_corpus import author_hash

API = "https://arctic-shift.photon-reddit.com/api"


def _get(endpoint: str, **params) -> list[dict]:
    """One page of a listing. Waits a second before each call, and longer before each retry."""
    for wait in (1, 2, 4, 8, 16):
        time.sleep(wait)
        try:
            response = requests.get(f"{API}/{endpoint}", params=params, timeout=60)
            response.raise_for_status()
            return response.json()["data"] or []
        except (requests.RequestException, ValueError, KeyError) as exc:
            error = exc
    raise error


def _listing(endpoint: str, subreddit: str, after: int, before: int) -> list[dict]:
    """Every item with after <= created_utc < before, oldest first. Each page restarts one second
    before the last item, so items sharing its second aren't skipped; repeats are dropped by id."""
    items: dict[str, dict] = {}
    while True:
        page = _get(endpoint, subreddit=subreddit, after=after, before=before, limit=100, sort="asc")
        new = {item["id"]: item for item in page if item["id"] not in items}
        items.update(new)
        if len(page) < 100:
            return list(items.values())
        if not new:  # 100 items within two seconds: the cursor can't move past them
            raise RuntimeError(f"{endpoint} is stuck at {after}; the listing would be cut short")
        after = max(after, _epoch(page[-1]) - 1)  # never back before the window


def _epoch(raw: dict) -> int:
    return int(float(raw["created_utc"]))


def _written(raw: dict) -> dict:
    return {"author_hash": author_hash(raw.get("author")),
            "created_utc": datetime.fromtimestamp(_epoch(raw), UTC).isoformat()}


def fetch_corpus(subreddit: str, after: datetime, before: datetime) -> list[dict]:
    """The window's posts, each with its comments. A comment on a thread that started before the
    window brings that thread's post in too. A comment whose post the archive doesn't have is left out."""
    window = int(after.timestamp()), int(before.timestamp())
    posts = {p["id"]: p for p in _listing("posts/search", subreddit, *window)}
    comments = defaultdict(list)
    for c in _listing("comments/search", subreddit, *window):
        comments[c["link_id"].removeprefix("t3_")].append(
            {"comment_id": f"t1_{c['id']}", "body": c.get("body") or "", "parent_id": c["parent_id"], **_written(c)})
    older = sorted(comments.keys() - posts.keys())
    for i in range(0, len(older), 100):
        posts.update((p["id"], p) for p in _get("posts/ids", ids=",".join(older[i:i + 100])))
    return [{"post_id": f"t3_{p['id']}", "title": p.get("title") or "", "body": p.get("selftext") or "",
             "url": f"https://reddit.com{p['permalink']}", "flair": p.get("link_flair_text"),
             "comments": comments[p["id"]], **_written(p)}
            for p in sorted(posts.values(), key=_epoch)]
