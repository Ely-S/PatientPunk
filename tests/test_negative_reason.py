"""A negative report records whether the drug harmed the author or just didn't work."""

import json
import re
import sqlite3
from pathlib import Path

import pytest

import pipeline.classify as classify
from models import ClassificationResult
from utilities import CANONICALIZED_MENTIONS, PipelineConfig
from utilities.db import ReportWriter

SCHEMA = (Path(__file__).parents[1] / "schema.sql").read_text(encoding="utf-8")


@pytest.mark.parametrize(("sentiment", "given", "stored"), [
    ("negative", "harm", "harm"),
    ("negative", "no_effect", "no_effect"),
    ("negative", None, "unclear"),
    ("negative", "something else", "unclear"),
    ("positive", "harm", None),
    ("neutral", "n/a", None),
])
def test_reason_is_kept_only_for_negatives(sentiment: str, given: str | None, stored: str | None) -> None:
    result = ClassificationResult.model_validate({"sentiment": sentiment, "signal": "strong", "negative_reason": given})
    assert result.negative_reason == stored


def test_negative_without_the_field_is_unclear() -> None:
    assert ClassificationResult(sentiment="negative", signal="weak").negative_reason == "unclear"


def test_a_listed_side_effect_is_harm() -> None:
    result = ClassificationResult.model_validate({
        "sentiment": "negative", "signal": "strong", "side_effects": [{"effect": "tired"}], "negative_reason": "no_effect"})
    assert result.negative_reason == "harm"


def test_classify_stores_the_reason_in_a_database_from_before_the_column(tmp_path: Path, monkeypatch) -> None:
    old_schema = re.sub(r",[^\n]*\n\s*negative_reason[^\n]*", "", SCHEMA)
    assert "negative_reason" not in old_schema
    db_path = tmp_path / "reports.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(old_schema)
        conn.executescript("""
            INSERT INTO treatment (canonical_name) VALUES ('ldn');
            INSERT INTO users (user_id, source_subreddit, scraped_at) VALUES ('a', 'test', 0);
            INSERT INTO posts (post_id, user_id, body_text, scraped_at) VALUES ('old', 'a', 'LDN did nothing.', 0);
            INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (1, 0, 'old', 'treatment_sentiment', '{}');
            INSERT INTO treatment_reports (run_id, post_id, drug_id, sentiment, signal_strength) VALUES (1, 'old', 1, 'negative', 'strong');
        """)
    posts = {"hurt": "LDN only made me worse.", "nothing": "LDN did nothing.", "helped": "LDN helped."}
    (tmp_path / CANONICALIZED_MENTIONS).write_text(json.dumps(
        [{"id": post, "text": text, "author": "a", "drugs_direct": ["ldn"]} for post, text in posts.items()]), encoding="utf-8")

    def reply(_client, message, **_kwargs):
        assert '"negative_reason"' in message
        return json.dumps([
            {"sentiment": "negative", "signal": "strong", "negative_reason": "harm"},
            {"sentiment": "negative", "signal": "strong", "negative_reason": "no_effect"},
            {"sentiment": "positive", "signal": "strong", "negative_reason": None},
        ])

    monkeypatch.setattr(classify, "llm_call", reply)
    config = PipelineConfig(client=None, output_dir=tmp_path, db_path=db_path)
    with ReportWriter(db_path, run_config={}, commit_hash="test") as writer:
        classify.run_classification(config, writer=writer, skip_prefilter=True)

    with sqlite3.connect(db_path) as conn:
        stored = dict(conn.execute("SELECT post_id, negative_reason FROM treatment_reports"))
    assert stored == {"old": None, "hurt": "harm", "nothing": "no_effect", "helped": None}
