"""
labels.py — Label every post with a study's codebook, one row per label, each with the author's words.

The codebook is a TOML file of [[label]] tables: name, group, means, and optionally not and example.
Each post goes to the model with its parent as context, several per call, and post_labels gets a row
per label. Runs append; post_labels_latest shows each post's newest run. The model call, batching and
retries are pipeline/report_context.py's.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import tomllib
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from import_posts import DELETED_USER_ID
from patientpunk._utils import clean_text
from patientpunk.db import apply_schema
from pipeline.report_context import (
    DEFAULT_PARENT_CHARS,
    DEFAULT_SOLO_ABOVE_CHARS,
    Step,
    StepSummary,
    make_batches,
    response_items,
    run_batches,
    serialize_batch,
)
from prompts.labels_config import STANCES, labels_system_prompt
from utilities import MODEL_FAST, LLMParseError, get_git_commit, llm_call, log
from utilities.db import ReportWriter, open_db, post_text

TOKENS_PER_ITEM = 600
_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[\W_]+")


@dataclass(frozen=True)
class Post:
    report_id: str  # the post's id, under the name the shared batching uses
    text: str
    replying_to: str


def load_codebook(path: Path) -> list[dict]:
    """The codebook's labels, or ValueError for a missing field or a repeated name."""
    labels = tomllib.loads(path.read_text(encoding="utf-8")).get("label") or []
    if not labels:
        raise ValueError(f"{path} has no [[label]] entries")
    for label in labels:
        if missing := [key for key in ("name", "group", "means") if not str(label.get(key) or "").strip()]:
            raise ValueError(f"{path}: label {label.get('name')!r} has no {', '.join(missing)}")
    if repeated := [name for name, n in Counter(label["name"] for label in labels).items() if n > 1]:
        raise ValueError(f"{path}: repeated label names {repeated}")
    return labels


def load_posts(conn: sqlite3.Connection, parent_chars: int = DEFAULT_PARENT_CHARS) -> list[Post]:
    """Every post with something to read by a known author. Ordered by a hash of the id, so a batch
    mixes threads and authors and is the same on every run."""
    posts = []
    for post_id, title, body, parent_id, ptitle, pbody, pparent in conn.execute(
            "SELECT p.post_id, p.title, p.body_text, p.parent_id, pp.title, pp.body_text, pp.parent_id FROM posts p "
            "LEFT JOIN posts pp ON pp.post_id = p.parent_id WHERE p.user_id != ?", (DELETED_USER_ID,)):
        text = _WS.sub(" ", post_text(clean_text(title), clean_text(body), parent_id)).strip()
        parent = _WS.sub(" ", post_text(clean_text(ptitle), clean_text(pbody), pparent)).strip()[:parent_chars]
        if text:
            posts.append(Post(post_id, text, parent if parent_id else ""))
    return sorted(posts, key=lambda p: hashlib.sha256(p.report_id.encode()).hexdigest())


def parse_labels(raw: str, ids: list[int], names: frozenset[str]) -> tuple[dict[int, list[tuple[str, str, str]]], int]:
    """({item id: [(label, stance, quote)]}, how many were dropped for an unknown label, stance or no quote)."""
    parsed, dropped = {}, 0
    for item_id, item in response_items(raw, ids).items():
        if not isinstance(item.get("labels"), list):
            raise LLMParseError('"labels" must be an array')
        parsed[item_id] = []
        for entry in item["labels"]:
            entry = entry if isinstance(entry, dict) else {}
            name, stance, quote = (str(entry.get(key) or "").strip() for key in ("label", "stance", "quote"))
            if name in names and stance in STANCES and quote:
                parsed[item_id].append((name, stance, quote))
            else:
                dropped += 1
    return parsed, dropped


def own_labels(labels: list[tuple[str, str, str]], text: str) -> list[tuple[str, str, str]]:
    """One entry per label, its quote in ``text``; "reports" wins over "denies" for the same label."""
    own, kept = _NON_ALNUM.sub("", text.lower()), {}
    for name, stance, quote in sorted(labels, key=lambda label: label[1] != "reports"):
        words = _NON_ALNUM.sub("", quote.lower())
        if words and words in own:
            kept.setdefault(name, (name, stance, quote))
    return list(kept.values())


def run_labels(client, db_path: Path, codebook: Path, *, model: str = MODEL_FAST, workers: int = 8, batch_size: int = 20,
               limit: int | None = None, passes: int = 1, call=None) -> tuple[StepSummary, int]:
    """Label every post; returns the run's summary and how many labels were dropped for a quote not in the post.

    With several ``passes`` every post is read that many times, each time beside other posts, and gets every label any
    pass found. A post that one pass could not read is not recorded as read."""
    labels = load_codebook(codebook)
    names = frozenset(label["name"] for label in labels)
    with closing(open_db(db_path)) as conn:
        apply_schema(conn)
        posts = load_posts(conn)[:limit]
    quote_drops, found_by = 0, Counter()  # found_by: passes that found a label -> labels
    earlier: dict[str, list[list[tuple[str, str, str]]]] = defaultdict(list)  # post -> what each finished pass found

    def write(writer: ReportWriter, post: Post, found: list[tuple[str, str, str]]) -> int:
        nonlocal quote_drops
        earlier[post.report_id].append(found)
        if len(earlier[post.report_id]) < passes:
            return 0
        found_by.update(Counter(name for one in earlier[post.report_id] for name, _, _ in own_labels(one, post.text)).values())
        found = [label for one in earlier[post.report_id] for label in one]
        kept = own_labels(found, post.text)
        quote_drops += len({name for name, _, _ in found}) - len(kept)
        return writer.write_labels(post.report_id, kept)

    step = Step(system=labels_system_prompt(labels), payload_fn=serialize_batch, write_fn=write,
                parse_fn=lambda raw, ids: parse_labels(raw, ids, names), tokens_per_item=TOKENS_PER_ITEM)
    config = {"model": model, "batch_size": batch_size, "passes": passes, "limit": limit, "parent_chars": DEFAULT_PARENT_CHARS,
              "solo_above_chars": DEFAULT_SOLO_ABOVE_CHARS, "labels": {label["name"]: label["group"] for label in labels},
              "codebook_sha256": hashlib.sha256(codebook.read_bytes()).hexdigest(),
              "prompt_sha256": hashlib.sha256(step.system.encode()).hexdigest()}
    log.info(f"{len(posts)} posts, {len(labels)} labels; model {model}")
    with ReportWriter(db_path, config, get_git_commit(), extraction_type="post_labels") as writer:
        for n in range(passes):
            again = sorted(posts, key=lambda p: hashlib.sha256(f"{n or ''}{p.report_id}".encode()).hexdigest())
            summary = run_batches(writer, client, make_batches(again, batch_size, DEFAULT_SOLO_ABOVE_CHARS), step, model,
                                  workers, call or llm_call)
    if passes > 1:
        log.info("Labels by how many passes found them: " + ", ".join(f"{n}: {found_by[n]}" for n in range(1, passes + 1)))
    read = sum(len(found) == passes for found in earlier.values())
    return replace(summary, reports=read, failed=len(posts) - read), quote_drops
