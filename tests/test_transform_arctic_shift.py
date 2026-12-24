"""Arctic Shift conversion: keyed username hash, repeats by Reddit id, bots, odd archive values. Made-up data, no API calls."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "Scrapers"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import transform_arctic_shift as tas  # noqa: E402
from db_to_corpus import author_hash, load_hash_key  # noqa: E402
from import_posts import DELETED_USER_ID, import_reddit_posts  # noqa: E402

KEY = "k" * 64


def _post(id, author="ann", title="same title", **extra):
    return {"id": id, "author": author, "title": title, "selftext": "b", "subreddit": "SCT", "created_utc": 1700000000,
            "permalink": f"/r/SCT/comments/{id}/x/", **extra}


def _comment(id, link, parent=None, author="bob", **extra):
    return {"id": id, "author": author, "body": "b", "subreddit": "SCT", "created_utc": 1700000100,
            "link_id": f"t3_{link}", "parent_id": parent or f"t3_{link}", **extra}


def _run(monkeypatch, tmp_path, posts, comments, *flags):
    for name, rows in (("p", posts), ("c", comments)):
        (tmp_path / f"{name}.ndjson").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    out = tmp_path / "out.json"
    monkeypatch.setattr(sys, "argv", ["tas", "--posts", str(tmp_path / "p.ndjson"), "--comments", str(tmp_path / "c.ndjson"),
                                      "--subreddit", "SCT", "--output", str(out), *flags])
    tas.main()
    return json.loads(out.read_text(encoding="utf-8"))


def test_the_unkeyed_hash_is_unchanged():
    assert author_hash("ann") == hashlib.sha256(b"ann").hexdigest()
    assert author_hash("[deleted]") is None and author_hash("[deleted]", KEY.encode()) is None


def test_a_key_file_changes_every_hash(monkeypatch, tmp_path):
    key_file = tmp_path / "key"
    key_file.write_text(KEY + "\n", encoding="utf-8")
    [post] = _run(monkeypatch, tmp_path, [_post("p1")], [_comment("c1", "p1", author="ann")], "--hash-key-file", str(key_file))
    assert post["author_hash"] == post["comments"][0]["author_hash"] == author_hash("ann", KEY.encode())
    assert post["author_hash"] != author_hash("ann")


@pytest.mark.parametrize("content", [None, "", " \n", "short"])
def test_a_missing_or_empty_key_stops_the_run(monkeypatch, tmp_path, content):
    key_file = tmp_path / "key"
    if content is not None:
        key_file.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        load_hash_key(key_file)
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, tmp_path, [_post("p1")], [], "--hash-key-file", str(key_file))
    assert e.value.code != 0 and not (tmp_path / "out.json").exists()


def test_an_empty_key_is_never_the_plain_hash():
    with pytest.raises(ValueError):
        author_hash("ann", b"")


def test_only_a_repeated_id_is_dropped(monkeypatch, tmp_path):
    """A second post with the same author and title is a different post, and its comments stay."""
    posts = [_post("p1"), _post("p2"), _post("p2", score=9)]
    comments = [_comment("c1", "p1"), _comment("c2", "p2"), _comment("c2", "p2", score=5)]
    out = _run(monkeypatch, tmp_path, posts, comments)
    assert [(p["post_id"], p["score"], [(c["comment_id"], c["score"]) for c in p["comments"]]) for p in out] == [
        ("t3_p1", 0, [("t1_c1", 0)]), ("t3_p2", 9, [("t1_c2", 5)])]


def test_the_subreddit_filter_applies_to_comments(monkeypatch, tmp_path):
    comments = [_comment("c1", "p1"), _comment("c2", "p1", subreddit="ADHD", crosspost_parent_list=[{"subreddit": "SCT"}])]
    posts = [_post("p1"), _post("p2", subreddit="ADHD", crosspost_parent_list=[{"subreddit": "SCT"}])]
    [post] = _run(monkeypatch, tmp_path, posts, comments)
    assert [c["comment_id"] for c in post["comments"]] == ["t1_c1"]


@pytest.mark.parametrize("name,bot", [
    ("AutoModerator", True), ("RemindMeBot", True), ("ocd_bot_", True), ("useles-converter-bot", True), ("SCT-ModTeam", True),
    ("TotesMessenger", True), ("Madeup__Robot", False), ("I_am_a_robot_example", False), ("BottledExample", False), ("ann", False),
    ("[deleted]", False), (None, False),
])
def test_is_bot(name, bot):
    assert tas.is_bot(name) is bot


def test_bots_import_as_context_under_deleted(monkeypatch, tmp_path):
    comments = [_comment("c1", "p1", author="RemindMeBot"), _comment("c2", "p1", parent="t1_c1")]
    _run(monkeypatch, tmp_path, [_post("p1")], comments)
    conn = sqlite3.connect(tmp_path / "posts.db")
    conn.executescript((REPO_ROOT / "schema.sql").read_text(encoding="utf-8"))
    import_reddit_posts(conn, tmp_path / "out.json", subreddit="SCT")
    rows = {i: (u, p) for i, u, p in conn.execute("SELECT post_id, user_id, parent_id FROM posts")}
    assert rows == {"t3_p1": (author_hash("ann"), None), "t1_c1": (DELETED_USER_ID, "t3_p1"), "t1_c2": (author_hash("bob"), "t1_c1")}


def test_a_repeated_bot_comment_is_counted_once(monkeypatch, tmp_path, capsys):
    """The bot list counts what was kept: not a repeat, and not a comment whose post is missing."""
    bot = {"author": "RemindMeBot"}
    comments = [_comment("c1", "p1", **bot), _comment("c1", "p1", **bot), _comment("c2", "gone", **bot)]
    _run(monkeypatch, tmp_path, [_post("p1")], comments)
    printed = capsys.readouterr().out
    assert "3 comments loaded, 1 skipped" in printed
    assert "1 accounts, 1 items" in printed


def test_text_timestamps_and_numeric_parents_are_repaired(monkeypatch, tmp_path):
    """The archive has both: a text epoch would import as no date, a base-10 parent as no parent."""
    comments = [_comment("jxm0abc", "p1"), _comment("c2", "p1", parent=int("jxm0abc", 36))]
    [post] = _run(monkeypatch, tmp_path, [_post("p1", created_utc="1700000000")], comments)
    assert post["created_utc"] == "2023-11-14T22:13:20+00:00"
    assert {c["comment_id"]: c["parent_id"] for c in post["comments"]} == {"t1_jxm0abc": "t3_p1", "t1_c2": "t1_jxm0abc"}
