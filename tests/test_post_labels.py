"""Codebook labelling: the prompt, parsing, the quote check and the writer. The model call is stubbed."""
import json
import sqlite3
from pathlib import Path

import pytest

from patientpunk._utils import LLMContentFilteredError
from pipeline.labels import load_codebook, load_posts, own_labels, parse_labels, run_labels
from prompts.labels_config import labels_system_prompt
from utilities import LLMParseError

SCHEMA_SQL = Path(__file__).parent.parent / "schema.sql"
CODEBOOK = """
[[label]]
name = "daydreams"
group = "symptom"
means = "They daydream."
not = "Planning."
example = "I daydream all day."
[[label]]
name = "has it"
group = "status"
means = "They say they have it."
"""


@pytest.fixture
def codebook(tmp_path: Path) -> Path:
    path = tmp_path / "codebook.toml"
    path.write_text(CODEBOOK)
    return path


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "t.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL.read_text())
        conn.executemany("INSERT INTO users VALUES (?, 't', 0)", [("a",), ("b",), ("deleted",)])
        conn.executemany("INSERT INTO posts (post_id, parent_id, user_id, title, body_text, scraped_at) VALUES (?,?,?,?,?,0)", [
            ("root", None, "a", "I have it", "I daydream a lot."), ("reply", "root", "b", None, "Same here."),
            ("gone", "root", "a", None, "[removed]"), ("bot", "root", "deleted", None, "I daydream too.")])
    return path


def label(name="daydreams", stance="reports", quote="I daydream"):
    return {"label": name, "stance": stance, "quote": quote}


def test_codebook_is_checked_and_rendered(codebook, tmp_path):
    prompt = labels_system_prompt(load_codebook(codebook))
    assert 'SYMPTOM\n- "daydreams": They daydream.\n  Not: Planning.\n  Example: "I daydream all day."' in prompt
    assert '- "has it": They say they have it.\n\nRules' in prompt
    for broken, message in ((CODEBOOK + CODEBOOK, "repeated"), ('[[label]]\nname = "x"', "no group, means"), ("", "no .*entries")):
        codebook.write_text(broken)
        with pytest.raises(ValueError, match=message):
            load_codebook(codebook)


def test_parse_drops_unknown_labels_and_needs_every_item():
    raw = json.dumps([{"item_id": 0, "labels": [label(), label("vibes"), label(stance="maybe"), label(quote=""), "x"]},
                      {"item_id": 1, "labels": []}])
    assert parse_labels(raw, [0, 1], frozenset({"daydreams"})) == ({0: [("daydreams", "reports", "I daydream")], 1: []}, 4)
    for bad in (raw, '[{"item_id": 0}]'):
        with pytest.raises(LLMParseError):
            parse_labels(bad, [0], frozenset({"daydreams"}))


def test_a_label_needs_its_own_posts_words():
    labels = [("a", "denies", "I don’t"), ("a", "reports", "I do"), ("b", "reports", "from another item"), ("c", "reports", "—")]
    assert own_labels(labels, "I do, but I don't always.") == [("a", "reports", "I do")]


def test_run_labels_known_authors_with_context_and_reruns_replace_the_view(db, codebook):
    seen = []

    def call(_client, prompt, **_):
        items = json.loads(prompt)["items"]
        seen.extend(items)
        return json.dumps([{"item_id": i["item_id"], "labels": [label(quote="Same here")]} for i in items])

    summary, quote_drops = run_labels(None, db, codebook, call=call)
    assert (summary.reports, summary.rows, summary.failed, quote_drops) == (2, 1, 0, 1)  # not the removed or deleted one
    assert {i["report"]: i.get("replying_to") for i in seen} == {
        "I have it I daydream a lot.": None, "Same here.": "I have it I daydream a lot."}
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT post_id, label, stance, quote FROM post_labels_latest").fetchall() == [
            ("reply", "daydreams", "reports", "Same here")]
        run_labels(None, db, codebook, call=lambda _c, p, **_: json.dumps(
            [{"item_id": i["item_id"], "labels": []} for i in json.loads(p)["items"]]))
        assert conn.execute("SELECT COUNT(*) FROM post_labels_latest").fetchone() == (0,)
        assert conn.execute("SELECT COUNT(*) FROM demographics_post_runs").fetchone() == (0,)  # not a demographics read


def test_a_blocked_post_costs_only_itself(db, codebook):
    def call(_client, prompt, **_):
        items = json.loads(prompt)["items"]
        if any(i["report"] == "Same here." for i in items):
            raise LLMContentFilteredError("blocked")
        return json.dumps([{"item_id": i["item_id"], "labels": [label()]} for i in items])

    summary, _ = run_labels(None, db, codebook, call=call)
    assert (summary.reports, summary.failed, summary.rows) == (1, 1, 1)


def test_a_second_pass_adds_what_the_first_missed_and_every_pass_must_read_a_post(db, codebook, monkeypatch):
    replies = {"I have it I daydream a lot.": [[], [label()]], "Same here.": [[label(quote="Same here")], None]}

    def call(_client, prompt, **_):
        items = json.loads(prompt)["items"]
        if len(items) > 1:
            return "not JSON"  # split, so each post is answered alone
        found = replies[items[0]["report"]][0] if len(replies[items[0]["report"]]) == 1 else replies[items[0]["report"]].pop(0)
        return "not JSON" if found is None else json.dumps([{"item_id": 0, "labels": found}])

    said = []
    monkeypatch.setattr("pipeline.labels.log.info", said.append)
    summary, _ = run_labels(None, db, codebook, passes=2, call=call)
    assert (summary.reports, summary.rows, summary.failed) == (1, 1, 1)
    assert "Labels by how many passes found them: 1: 1, 2: 0" in said
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT label, quote FROM post_labels_latest").fetchall() == [("daydreams", "I daydream")]


def test_batches_are_the_same_every_run(db):
    with sqlite3.connect(db) as conn:
        assert load_posts(conn) == load_posts(conn)
