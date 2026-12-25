"""Test that a fresh DB can be created from schema.sql and populated with sample data."""
import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest

import extract_demographics_conditions
from import_posts import import_reddit_posts
from run_sentiment_pipeline import run_pipeline
from extract_demographics_conditions import run_demographics
from patientpunk.db import query_treatment_outcomes
from pipeline.doses import run_dose_extraction
from utilities import PipelineConfig


# ---------------------------------------------------------------------------
# Fake Anthropic client for deterministic pipeline testing
# ---------------------------------------------------------------------------
#
# The sentiment pipeline makes three kinds of LLM calls (extract, canonicalize,
# prefilter+classify). Instead of hitting the real API in CI, we route by
# prompt-content fingerprint and return canned JSON.
#
# Expected flow over sample_data.json (LDN discussion):
#   extract     → Post1/Post2 mention LDN directly; comments don't.
#                 Upstream context propagates LDN from Post1 to Comment1/2.
#   is_only_questions() drops Post1 ("Do you like LDN?") and Comment2
#                 ("Have you tried the gym?").
#   canonicalize→ {"ldn": "ldn"} (only one drug).
#   prefilter   → Post2 is an article (no personal experience) → no;
#                 Comment1 ("I love it so much") → yes.
#   classify    → Comment1 is positive/strong; UseOnly is retained as neutral/n/a.
#                 AdviceOnly passes the fast gate but is rejected by the classifier.

def _stub_response(messages, system):
    prompt = messages[0]["content"] if messages else ""

    # Demographics and conditions, one post at a time (POST_DEMOGRAPHICS_PROMPT). Route by post body so user "b"
    # (who posts "I love it so much!!!") gets a populated profile, exercising the non-null path.
    if "Below is one Reddit post or comment" in prompt:
        if "I love it so much" in prompt:
            return json.dumps({
                "age": {"value": 34, "evidence": "34"},
                "sex": {"value": "F", "evidence": "F"},
                "country": {"value": "US", "evidence": "US"},
                "state": {"value": "Texas", "evidence": "Texas"},
                "city": None,
                "conditions": [{"name": "fibromyalgia", "type": "illness", "evidence": "fibro"}],
            })
        return json.dumps({"age": None, "sex": None, "country": None, "state": None, "city": None,
                           "conditions": []})

    # Canonicalize: "identify true synonyms" is in CANONICALIZE_COMPOUND_PROMPT.
    if "identify true synonyms" in prompt:
        end = prompt.rindex("]") + 1
        start = prompt.rindex("[", 0, end)
        names = json.loads(prompt[start:end])
        return json.dumps({n: n for n in names})

    # Prefilter: "Does the AUTHOR express personal experience" is in PREFILTER_PROMPT.
    if "Does the AUTHOR express personal experience" in prompt:
        blocks = re.split(r"--- \d+ ---", prompt)[1:]
        return json.dumps(["yes" if any(s in b for s in ("I love it", "I take 20 mg", "Consider LDN")) else "no" for b in blocks])

    # Classify (batch): per classify_batch() in src/pipeline/classify.py.
    if "Classify each entry separately" in prompt:
        assert '"personal_use" (boolean)' in prompt
        blocks = re.split(r"--- Entry \d+ ---", prompt)[1:]
        return json.dumps([
            {"sentiment": "neutral", "signal": "n/a", "personal_use": "I take 20 mg" in b}
            if "I take 20 mg" in b or "Consider LDN" in b else {"sentiment": "positive", "signal": "strong"}
            for b in blocks
        ])

    if system and "You extract the doses of" in str(system):
        return json.dumps([
            {"item_id": it["item_id"], "doses": [{"low": 20, "high": 20, "unit": "mg", "outcome": "unclear", "quote": it["report"], "attribution": "target"}]
             if "I take 20 mg" in it["report"] else []}
            for it in json.loads(prompt)["items"]
        ])

    # Classify (per-item fallback): system prompt identifies it.
    if system and "Classify Reddit posts/comments" in (
        system if isinstance(system, str) else json.dumps(system)
    ):
        return json.dumps({"sentiment": "positive", "signal": "strong"})

    # Extract: EXTRACT_PROMPT text fingerprint.
    if "list all drugs, medications, supplements" in prompt:
        blocks = re.split(r"--- \d+ ---", prompt)[1:]
        return json.dumps([["ldn"] if "ldn" in b.lower() else [] for b in blocks])

    raise AssertionError(
        f"FakeAnthropic got unrecognized prompt (first 300 chars): {prompt[:300]!r}"
    )


class _FakeStream:
    def __init__(self, text):
        self._text = text

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get_final_message(self):
        return SimpleNamespace(content=[SimpleNamespace(text=self._text)])


class _FakeMessages:
    def __init__(self, calls):
        self._calls = calls

    def create(self, *, messages, system=None, **_):
        self._calls.append((messages, system))
        return SimpleNamespace(
            content=[SimpleNamespace(text=_stub_response(messages, system))]
        )

    def stream(self, *, messages, system=None, **_):
        self._calls.append((messages, system))
        return _FakeStream(_stub_response(messages, system))


class FakeAnthropic:
    """Stand-in for anthropic.Anthropic — no network, deterministic, records calls."""

    def __init__(self):
        self.calls: list[tuple[list, object]] = []
        self.messages = _FakeMessages(self.calls)

    def prompts_matching(self, needle: str) -> list[str]:
        return [m[0]["content"] for m, _ in self.calls if needle in m[0]["content"]]


SCHEMA = Path(__file__).parent.parent / "schema.sql"
SAMPLE = Path(__file__).parent / "sample_data.json"

# Derive expectations from the fixture file so adding/removing posts in
# sample_data.json surfaces as a clear failure rather than a magic-number mismatch.
SAMPLE_POSTS = json.loads(SAMPLE.read_text(encoding="utf-8"))
EXPECTED_POST_IDS = {p["post_id"] for p in SAMPLE_POSTS} | {
    c["comment_id"] for p in SAMPLE_POSTS for c in p["comments"]
}
EXPECTED_USERS = {p["author_hash"] for p in SAMPLE_POSTS} | {
    c["author_hash"] for p in SAMPLE_POSTS for c in p["comments"]
}


class DB(NamedTuple):
    conn: sqlite3.Connection
    path: Path


@pytest.fixture(scope="class")
def db(tmp_path_factory: pytest.TempPathFactory) -> DB:
    """On-disk DB initialised from schema.sql, shared across the test class."""
    path = tmp_path_factory.mktemp("db") / "test.db"
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return DB(conn=conn, path=path)


class TestPopulateDbEndToEnd:
    """Sequential end-to-end: schema → import → demographics → sentiment pipeline.

    Grouped in a class so pytest runs methods in definition order — these steps
    share state via the class-scoped `db` fixture and must run in sequence.
    """

    def test_1_schema_creates_all_tables(self, db: DB):
        tables = {
            row[0]
            for row in db.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        }
        assert tables == {
            "conditions",
            "demographic_claims",
            "extraction_runs",
            "post_labels",
            "post_runs",
            "posts",
            "report_doses",
            "report_effects",
            "report_runs",
            "sqlite_sequence",  # SQLite's own table, created by the AUTOINCREMENT ids
            "treatment",
            "treatment_reports",
            "user_profiles",
            "users",
            "variables",
        }

    def test_2_foreign_keys_enforced(self, db: DB):
        """Schema PRAGMA aside, verify FKs actually fire on this connection."""
        with pytest.raises(sqlite3.IntegrityError):
            db.conn.execute(
                "INSERT INTO posts (post_id, user_id, body_text, scraped_at) "
                "VALUES ('orphan', 'nonexistent_user', 'x', 0)"
            )
        db.conn.rollback()

    def test_3_populate_users_and_posts(self, db: DB):
        import_reddit_posts(db.conn, SAMPLE, subreddit="test_subreddit")

        post_count = db.conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        user_count = db.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        assert post_count == len(EXPECTED_POST_IDS)
        assert user_count == len(EXPECTED_USERS)

    def test_4_import_is_idempotent(self, db: DB):
        """Re-importing the same sample must not duplicate rows."""
        import_reddit_posts(db.conn, SAMPLE, subreddit="test_subreddit")
        post_count = db.conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        user_count = db.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        assert post_count == len(EXPECTED_POST_IDS)
        assert user_count == len(EXPECTED_USERS)

    def test_5_extract_demographic_data(self, db: DB, monkeypatch):
        fake = FakeAnthropic()
        monkeypatch.setattr(
            extract_demographics_conditions, "get_client", lambda: fake
        )
        run_demographics(db.path)

        # Every user gets a profile row (even all-null ones).
        profile_ids = {
            row[0] for row in db.conn.execute("SELECT user_id FROM user_profiles")
        }
        assert profile_ids == EXPECTED_USERS

        # User "b" should have the populated demographics via the stub's routing.
        populated = db.conn.execute(
            "SELECT age_bucket, age, sex, sex_stated, location FROM user_profiles WHERE user_id = 'b'"
        ).fetchone()
        assert populated == ("30s", 34.0, "female", "F", "United States / Texas")

        # And the condition from user b's extraction should be recorded.
        conditions = db.conn.execute(
            "SELECT user_id, condition_name, condition_type FROM conditions"
        ).fetchall()
        assert conditions == [("b", "fibromyalgia", "illness")]

    def test_6_sentiment_pipeline(self, db: DB):
        db.conn.executemany(
            "INSERT INTO posts (post_id, user_id, body_text, scraped_at) VALUES (?, 'b', ?, 0)",
            [("UseOnly", "I take 20 mg LDN daily."), ("AdviceOnly", "Consider LDN.")],
        )
        db.conn.commit()
        # An old negative decision must not hide the newly eligible use report.
        (db.path.parent / "prefilter_results.json").write_text(json.dumps({"UseOnly:ldn": False}))
        fake = FakeAnthropic()
        config = PipelineConfig(
            client=fake,
            output_dir=db.path.parent,
            db_path=db.path,
        )
        run_pipeline(config)

        # Exactly one canonical treatment was written.
        treatments = db.conn.execute(
            "SELECT canonical_name FROM treatment"
        ).fetchall()
        assert treatments == [("ldn",)]

        # Retain confirmed use without assigning an outcome.
        reports = db.conn.execute(
            "SELECT post_id, user_id, sentiment, signal_strength "
            "FROM treatment_reports ORDER BY post_id"
        ).fetchall()
        assert reports == [("Comment1", "b", "positive", "strong"), ("UseOnly", "b", "neutral", "n/a")]
        outcomes = query_treatment_outcomes(db.conn, drug="ldn")
        assert (outcomes[0]["n_reports"], outcomes[0]["pct_positive"], outcomes[0]["avg_sentiment"]) == (1, 100.0, 1.0)

        # Negative space: Post1 (question), Post2 (article, prefilter=no),
        # Comment2 (question), and AdviceOnly must NOT have reports.
        filtered_out = db.conn.execute(
            "SELECT post_id FROM treatment_reports "
            "WHERE post_id IN ('Post1', 'Post2', 'Comment2', 'AdviceOnly')"
        ).fetchall()
        assert filtered_out == []

        # The strong classifier decides whether the three candidates are retained.
        # Parent-post text ("Do you like LDN") may appear as upstream context,
        # so we assert on entry count: the prompt batches one Entry per pair.
        classify_prompts = fake.prompts_matching("Classify each entry separately")
        assert len(classify_prompts) == 1
        assert classify_prompts[0].count("--- Entry ") == 3
        assert "I love it so much" in classify_prompts[0]

        # The retained use report reaches dose extraction with an unknown outcome.
        dose_run = run_dose_extraction(fake, db.path, "ldn", workers=1)
        assert (dose_run.reports, dose_run.rows, dose_run.failed) == (2, 1, 0)
        assert db.conn.execute(
            "SELECT tr.post_id, d.low, d.high, d.unit, d.outcome FROM report_doses d "
            "JOIN treatment_reports tr ON tr.report_id = d.report_id"
        ).fetchall() == [("UseOnly", 20.0, 20.0, "mg", "unclear")]

        # --personal-use-only: an outcome without the author's own use ("I love it" is answered so here) isn't stored.
        only = db.path.parent / "personal"
        only.mkdir()
        run_pipeline(PipelineConfig(client=FakeAnthropic(), output_dir=only, db_path=db.path, reclassify=True, personal_use_only=True))
        latest = "SELECT post_id FROM treatment_reports WHERE run_id = (SELECT MAX(run_id) FROM treatment_reports)"
        assert db.conn.execute(latest).fetchall() == [("UseOnly",)]
