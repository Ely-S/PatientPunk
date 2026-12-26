"""Paraphrases for the r/SCT website, on made-up posts and a stubbed model."""
import json
import sqlite3
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import paraphrase as p  # noqa: E402
from authors import HAS, NOT, SUSPECTS  # noqa: E402
from local_page import Log  # noqa: E402

THEMES = ("losing track", "late for work")
POST = "Invented: my keys go missing every single morning and nobody at home believes me."


@pytest.mark.parametrize(("text", "why"), [
    ("They often can't find everyday things.", None), ("They say their keys go missing every single day.", "5 words"),
    ("They say KEYS, go missing: every single day.", "5 words"), ("They lost 3 things.", "digit"), ("See www.example for more.", "link"),
    ("They follow u/made_up_name closely.", "username"), ("Many adults with CDS lose things.", "claim")])
def test_check(text, why):
    found = p.problem(text, POST)
    assert (found is None) if why is None else why in found


@pytest.fixture
def db(tmp_path):
    path, book = tmp_path / "t.db", tmp_path / "c.toml"
    book.write_text("".join(f'[[label]]\nname = "{n}"\ngroup = "{g}"\nmeans = "m"\n' for n, g in
                            [(HAS, "status"), (SUSPECTS, "status"), (NOT, "status"), (THEMES[0], "theme"), (THEMES[1], "daily impact"), ("daydreams", "daydreaming")]))
    with sqlite3.connect(path) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (?, 0, 'x', ?, '{}')",
                         [(1, "treatment_sentiment"), (3, "post_labels"), (4, "demographics")])
        conn.execute("INSERT INTO treatment (id, canonical_name) VALUES (1, 'atomoxetine')")
        for a in range(12):  # 0-5 have it, 6-7 suspect it, 8 doesn't, 9 doesn't say, 10 is a minor, 11 took a medicine
            status = HAS if a < 6 or a > 9 else SUSPECTS if a < 8 else NOT if a == 8 else None
            conn.execute("INSERT INTO users VALUES (?, 'SCT', 0)", (f"u{a}",))
            conn.execute("INSERT INTO user_profiles (user_id, run_id, ever_minor) VALUES (?, 4, ?)", (f"u{a}", int(a == 10)))
            for n in range(2):
                post, text = f"p{a}_{n}", "x" * 100 + (" suicidal" if a == 5 else "")
                conn.execute("INSERT INTO posts (post_id, user_id, body_text, post_date, scraped_at) VALUES (?, ?, ?, 1700000000, 0)", (post, f"u{a}", text))
                conn.executemany("INSERT INTO post_runs VALUES (?, ?)", [(3, post), (4, post)])
                conn.executemany("INSERT INTO post_labels VALUES (3, ?, ?, ?, 'q')",
                                 [(post, THEMES[0], "reports"), (post, THEMES[1], "reports" if a < 2 else "denies"), (post, "daydreams", "reports")]
                                 + ([(post, status, "reports")] if status else []))
                if a == 11:
                    conn.execute("INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength) VALUES (1, ?, 'u11', 1, 'neutral', 'n/a')", (post,))
    return path, book


def test_draw_takes_eligible_authors_once_and_rare_themes_first(db):
    with p.read_only(db[0]) as conn:
        chosen, again = p.draw(conn, db[1]), p.draw(conn, db[1])
    assert chosen == again
    authors = [i["post_id"].split("_")[0] for i in chosen]
    assert len(set(authors)) == len(authors) and set(authors) <= {f"p{a}" for a in (0, 1, 2, 3, 4, 6, 7)}
    assert [i["theme"] for i in chosen] == [THEMES[1]] * 2 + [THEMES[0]] * 3


def test_each_post_is_sent_once_and_bad_replies_are_kept_out():
    items = [{"post_id": f"p{n}", "theme": "t", "means": "m", "text": POST} for n in range(23)]
    calls = []

    def call(prompt):
        calls.append(prompt)
        if prompt.count("=== ITEM") == 3:
            raise ValueError("not JSON")
        return {"items": [{"item": 0, "paraphrase": "Skip."}, {"item": 1, "paraphrase": "They lose things 4 times."}]
                + [{"item": n, "paraphrase": "They misplace things."} for n in range(2, 9)]}

    rows = p.paraphrase(items, call)
    assert len(calls) == 3 and [r["post_id"] for r in rows] == [i["post_id"] for i in items]
    assert [r["problem"] for r in rows[:3]] == ["skipped by the model", "a digit", None]
    assert rows[9]["problem"] == "no usable reply" and {r["problem"] for r in rows[20:]} == {"no usable reply"}


def test_review_then_apply(tmp_path):
    rows = [{"post_id": f"p{n}", "theme": THEMES[n % 2], "paraphrase": f"They <i>misplace</i> things{'.' * n}", "problem": None if n else "a digit"} for n in range(4)]
    log = Log(tmp_path / "review.jsonl")
    app = p.make_app(rows, {f"p{n}": POST for n in range(4)}, log)
    send = lambda post, **f: app("/", {"post_id": [post], **{k: [v] for k, v in f.items()}})  # noqa: E731
    header, page = app("/", {})
    assert "3 left" in header and "They &lt;i&gt;misplace" in page and "Invented: my keys" in page and "Undo" not in page
    send("p1", text="They misplace “things”.", approve="1")
    assert not log.events and "search isn’t ticked" in app("/", {})[1]
    send("p1", text="Their keys go missing every single day.", approve="1", searched="1")
    assert not log.events and "5 words in a row" in app("/", {})[1] and "Their keys" in app("/", {})[1]
    send("p2", text="stale", approve="1", searched="1")
    assert not log.events
    send("p1", text="They misplace “things”.", approve="1", searched="1")
    send("p2", text="x", reject="1")
    app("/", {"undo": ["1"]})
    assert 'value="p2"' in app("/", {})[1]
    send("p2", text="", reject="1")
    assert 'value="p3"' in app("/", {})[1]
    content = tmp_path / "content.toml"
    content.write_text('approved = false\n\n[site]\ntitle = "T"\n\n' + "\n\n".join(
        f'[[finding]]\nabout = "{t}"\ntext = "a = [[b]]"\nresearch = "consistent"\nlimits = "l"' for t in THEMES) + '\n\n[[question]]\ntitle = "q"\n')
    before = tomllib.loads(content.read_text())
    p.apply(tmp_path, content)
    p.apply(tmp_path, content)  # again changes nothing
    after = tomllib.loads(content.read_text())
    assert after["finding"][1].pop("paraphrases") == [{"text": "They misplace “things”.", "checked": log.events[0]["at"][:10]}]
    assert after == before
    kept = content.read_text().replace('about = "late for work"', 'about = "something else"')
    content.write_text(kept)
    with pytest.raises(SystemExit, match="late for work"):
        p.apply(tmp_path, content)
    assert content.read_text() == kept


def test_make_never_reads_the_posts_twice(tmp_path):
    (tmp_path / "paraphrases.jsonl").write_text(json.dumps({}) + "\n")
    with pytest.raises(SystemExit, match="Already made"):
        p.make(tmp_path, tmp_path / "none.db", tmp_path / "none.toml")
