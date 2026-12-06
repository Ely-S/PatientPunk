"""Read who the patient is in each post: the author, or someone the author cares for.

The demographics step records only what an author says about themselves. In a cancer community
many authors write about a parent or partner, so a search for patients needs that person's age,
sex and illness, not the carer's. This step asks one more question of each post and stores the
answers in patient_claims (schema.sql), reusing the demographics step's reply checks, retries and
worker pool. A post is read once: a failed read leaves no post_runs row, so the next run retries it.
"""
import hashlib
import re
import sqlite3
import time
from importlib import resources

from patientpunk._utils import LLMContentFilteredError, wrap_untrusted_text
from patientpunk.db import register_run

import extract_demographics_conditions as demographics
from import_posts import DELETED_USER_ID
from utilities import (
    MODEL_FAST,
    LLMParseError,
    get_client,
    get_git_commit,
    log,
    parse_json_object,
)

RUN_TYPE = "patient_role"
PROMPT = resources.files("recruitment").joinpath("patient_role.txt").read_text(encoding="utf-8")
UNREAD_POSTS = (
    "FROM posts p WHERE p.user_id != ? AND NOT EXISTS (SELECT 1 FROM post_runs pr "
    f"JOIN extraction_runs r ON r.run_id = pr.run_id WHERE pr.post_id = p.post_id AND r.extraction_type = '{RUN_TYPE}')")


def _quoted(item: object) -> tuple[str, str] | None:
    """(value, evidence) from a {"value", "evidence"} item, or None when either is missing."""
    if not isinstance(item, dict) or not isinstance(item.get("evidence"), str) or not item["evidence"].strip():
        return None
    value = str(item.get("value") or "").strip().lower()  # true -> "true"
    return (value, item["evidence"].strip()) if value else None


_STRAIGHT = str.maketrans("‘’“”", "''" + '""')


def _anothers(quote: str) -> bool:
    """Whether a quote names the patient of the person being replied to ("your mom"), not one of the
    author's own ("my mom is your dad's age"). The model reads about one in 40 of these as the author's."""
    return (re.search(r"\byours?\b", quote, re.IGNORECASE) is not None
            and re.search(r"\b(i|my|our|we)\b", quote, re.IGNORECASE) is None)


def _flat(words: str) -> str:
    """Lower case with single spaces and straight quotes, so a quote matches its post across a line
    break or a curly apostrophe the model wrote back straight."""
    return " ".join(words.lower().translate(_STRAIGHT).split())


def parse_reply(raw: str, text: str = "") -> list[tuple[str, str, str]]:
    """(field, value, evidence) claims from a reply; none when the post states no role. Only a
    carer's reply keeps the rest (a patient's own details belong to the demographics step), with
    age, sex and conditions checked by that step's rules. Every quote must be in ``text``, the post."""
    result = parse_json_object(raw)
    if "role" not in result:
        raise LLMParseError("Expected a patient-role JSON object")
    if result["role"] in ("patient", "carer"):
        raise LLMParseError("A role without its quote")  # asked again: dropping it would lose a known patient
    role = _quoted(result["role"])
    if role is None or role[0] not in ("patient", "carer") or _anothers(role[1]):
        return []
    claims = [("role", *role)]
    if role[0] == "carer":
        if relation := _quoted(result.get("relation")):
            if _anothers(relation[1]):
                return []
            claims.append(("relation", *relation))
        if (deceased := _quoted(result.get("deceased"))) and deceased[0] == "true" and not _anothers(deceased[1]):
            claims.append(("deceased", *deceased))
        stated = demographics.parse_claims({name: result.get(name) for name in ("age", "sex")}, text)
        claims += [(name, value, evidence) for name, (value, evidence) in stated.items()]
        claims += [("condition", name, evidence)
                   for name, _, _, evidence in demographics.parse_conditions(result, text) or []]
    if text and not all(_flat(quote) in _flat(text) for _, _, quote in claims):
        raise LLMParseError("A quote that isn't in the post")  # asked again: the page shows it as the post's words
    return claims


def read_post(client, text: str) -> list[tuple[str, str, str]]:
    if not text:
        return []  # a removed or empty post: recorded as read, with no model call
    try:
        return demographics._ask(client, PROMPT + wrap_untrusted_text(text), lambda raw: parse_reply(raw, text))
    except LLMContentFilteredError:
        return []  # the filter blocks the same post every time: recorded as read, with nothing found


def run_patient_roles(conn: sqlite3.Connection) -> dict:
    """Read every post no patient_role run has read and store its claims. Returns the run's counts."""
    posts = conn.execute(f"SELECT p.post_id, p.title, p.body_text {UNREAD_POSTS}", (DELETED_USER_ID,)).fetchall()
    run_id = register_run(conn, RUN_TYPE, {
        "model": MODEL_FAST, "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
        "max_reply_tokens": demographics.MAX_REPLY_TOKENS, "temperatures": demographics.TEMPERATURES,
    }, commit_hash=get_git_commit())
    counts = {"run_id": run_id, "posts_read": 0, "posts_failed": 0, "claims": 0}
    jobs = ((post_id, demographics._post_text(title, body)) for post_id, title, body in posts)
    for post_id, claims in demographics._in_parallel(get_client(), jobs, read_post):
        if claims is None:
            counts["posts_failed"] += 1
            continue
        conn.execute("INSERT INTO post_runs (run_id, post_id) VALUES (?, ?)", (run_id, post_id))
        # parse_conditions keeps one entry per canonical name, so (post_id, field, value) can't repeat.
        conn.executemany("INSERT INTO patient_claims (run_id, post_id, field, value, evidence) VALUES (?, ?, ?, ?, ?)",
                         [(run_id, post_id, *claim) for claim in claims])
        counts["posts_read"] += 1
        counts["claims"] += len(claims)
        if counts["posts_read"] % 200 == 0:
            conn.commit()
            log.info("Patient roles: read %d of %d posts", counts["posts_read"], len(posts))
    conn.execute("UPDATE extraction_runs SET finished_at = ? WHERE run_id = ?", (int(time.time()), run_id))
    conn.commit()
    return counts
