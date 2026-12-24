#!/usr/bin/env python3
"""
Transform Arctic Shift bulk download files into subreddit_posts.json.

Arctic Shift's download tool produces two separate NDJSON files:
  - posts file: one JSON object per line, each a Reddit submission
  - comments file: one JSON object per line, each a Reddit comment

This script:
  1. Reads both files (supports .zst compressed or plain .jsonl/.ndjson)
  2. Keeps one subreddit, and one copy of each Reddit id (the last one read)
  3. Groups comments under their parent posts via link_id
  4. Hashes all usernames for privacy: SHA-256, or HMAC-SHA-256 with --hash-key-file
  5. Drops the author of bot items (see is_bot), so the importer stores them under its `deleted`
     user: replies keep their context and nothing counts the bot as a patient
  6. Outputs subreddit_posts.json in the same format as scrape_corpus.py

Usage:
    python transform_arctic_shift.py --posts posts.ndjson --comments comments.ndjson
    python transform_arctic_shift.py --posts posts.zst --comments comments.zst
    python transform_arctic_shift.py --posts posts.ndjson --comments comments.ndjson --output output/subreddit_posts.json

The output is compatible with both pipelines (Scrapers/demographic_extraction/
and src/run_pipeline.py).
"""

import argparse
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from db_to_corpus import author_hash, load_hash_key, utc_iso

# A name ending in "bot" ("RemindMeBot", "ocd_bot_"), but not "robot", which people use; and a subreddit's shared
# "<name>-ModTeam" account, which is not one person.
_BOT_NAME = re.compile(r"(?<!ro)bot[_-]?$|-modteam$", re.IGNORECASE)
# Bots the pattern misses, in lower case.
BOT_NAMES = frozenset({
    "automoderator", "autotldr", "bot_metric", "grammar-bot-elite", "linkfixerbotsnr", "mentionhelper",
    "thehelperdroid", "totesmessenger",
})


def is_bot(author) -> bool:
    return isinstance(author, str) and (author.lower() in BOT_NAMES or _BOT_NAME.search(author) is not None)


def person_hash(author, key: bytes | None) -> str | None:
    """author_hash, or None for a bot as for a deleted account."""
    return None if is_bot(author) else author_hash(author, key)


def full_parent_id(parent_id) -> str:
    """Reddit's prefixed parent id. Some archived comments hold a parent comment's id as a base-10 number instead."""
    if not isinstance(parent_id, int):
        return parent_id or ""
    digits = ""
    while parent_id:
        parent_id, digit = divmod(parent_id, 36)
        digits = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + digits
    return f"t1_{digits}"


def open_ndjson(path: Path):
    """Yield JSON objects from an NDJSON file. Supports .zst compression."""
    if path.suffix == ".zst":
        try:
            import zstandard as zstd
        except ImportError:
            sys.exit("zstandard package required for .zst files: pip install zstandard")
        with open(path, "rb") as fh:
            dctx = zstd.ZstdDecompressor()
            with dctx.stream_reader(fh) as reader:
                text_stream = io.TextIOWrapper(reader, encoding="utf-8")
                for line in text_stream:
                    line = line.strip()
                    if line:
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            continue
    else:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue


def build_comment(c: dict, key: bytes | None = None) -> dict:
    """Transform an Arctic Shift comment into our format."""
    return {
        "comment_id": f"t1_{c.get('id', '')}",
        "body": c.get("body", ""),
        "author_hash": person_hash(c.get("author"), key),
        "created_utc": utc_iso(c.get("created_utc", "")),
        "score": c.get("score", 0),
        "parent_id": full_parent_id(c.get("parent_id")),
    }


def build_post(p: dict, comments: list[dict], key: bytes | None = None) -> dict:
    """Transform an Arctic Shift post into our format."""
    return {
        "post_id": f"t3_{p.get('id', '')}",
        "title": p.get("title", ""),
        "body": p.get("selftext", ""),
        "author_hash": person_hash(p.get("author"), key),
        "created_utc": utc_iso(p.get("created_utc", "")),
        "score": p.get("score", 0),
        "num_comments_api": p.get("num_comments", 0),
        "comments_fetched": len(comments),
        "url": f"https://reddit.com{p.get('permalink', '')}",
        "flair": p.get("link_flair_text"),
        "comments": comments,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Transform Arctic Shift bulk downloads into subreddit_posts.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python transform_arctic_shift.py --posts posts.ndjson --comments comments.ndjson
  python transform_arctic_shift.py --posts posts.zst --comments comments.zst
  python transform_arctic_shift.py --posts posts.ndjson --comments comments.ndjson --output 6mo.json
        """,
    )
    parser.add_argument("--posts", required=True, type=Path, help="Path to posts NDJSON file (.ndjson, .jsonl, or .zst)")
    parser.add_argument("--comments", required=True, type=Path, help="Path to comments NDJSON file (.ndjson, .jsonl, or .zst)")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent.parent / "output" / "subreddit_posts.json", help="Output path (default: output/subreddit_posts.json)")
    parser.add_argument("--subreddit", default="covidlonghaulers", help="Subreddit name for filtering (default: covidlonghaulers)")
    parser.add_argument("--hash-key-file", type=Path, default=None,
                        help="Text file with a secret key for the username hash (default: plain SHA-256, as older databases use)")
    args = parser.parse_args()
    try:
        key = load_hash_key(args.hash_key_file) if args.hash_key_file is not None else None
    except ValueError as e:
        parser.error(str(e))
    print(f"Username hash: {'HMAC-SHA-256 with a key' if key else 'plain SHA-256'}")

    def in_subreddit(item: dict) -> bool:
        return not args.subreddit or (item.get("subreddit") or "").lower() == args.subreddit.lower()

    print(f"Reading posts from {args.posts}...")
    posts_by_id: dict[str, dict] = {}
    post_count = 0
    for p in open_ndjson(args.posts):
        if not in_subreddit(p):
            continue
        posts_by_id[p.get("id", "")] = p
        post_count += 1
        if post_count % 5000 == 0:
            print(f"  {post_count} posts read...")
    print(f"  {post_count} posts loaded.")

    print(f"\nReading comments from {args.comments}...")
    # Built as they are read: a large subreddit's raw comments do not fit in memory. Id -> (post id, bot name or None, comment).
    comments_by_id: dict[str, tuple[str, str | None, dict]] = {}
    comment_count = 0
    for c in open_ndjson(args.comments):
        if not in_subreddit(c):
            continue
        author = c.get("author")
        comments_by_id[c.get("id", "")] = (
            c.get("link_id", "").removeprefix("t3_"), author if is_bot(author) else None, build_comment(c, key))
        comment_count += 1
        if comment_count % 50000 == 0:
            print(f"  {comment_count} comments read...")

    bots = Counter(p["author"] for p in posts_by_id.values() if is_bot(p.get("author")))
    comments_by_post: dict[str, list[dict]] = defaultdict(list)
    orphans = 0
    for post_id, bot, comment in comments_by_id.values():
        if post_id not in posts_by_id:
            orphans += 1
            continue
        comments_by_post[post_id].append(comment)
        if bot:
            bots[bot] += 1
    print(f"  {comment_count} comments loaded, {orphans} skipped (no matching post).")

    print("\nBuilding output...")
    output: list[dict] = []
    for post_id, p in posts_by_id.items():
        post_comments = sorted(comments_by_post.get(post_id, []), key=lambda c: c["created_utc"])
        output.append(build_post(p, post_comments, key))
    output.sort(key=lambda p: p["created_utc"])
    duplicates = post_count - len(posts_by_id)
    duplicate_comments = comment_count - len(comments_by_id)

    # Write output
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    total_comments = sum(p["comments_fetched"] for p in output)
    deleted_authors = sum(1 for p in output if p["author_hash"] is None)

    print(f"\n{'=' * 60}")
    print(f"  Done!")
    print(f"  Posts:              {len(output)}")
    print(f"  Repeated ids:       {duplicates} posts, {duplicate_comments} comments")
    print(f"  Total comments:     {total_comments}")
    print(f"  No author (posts):  {deleted_authors} (deleted accounts and bots)")
    print(f"  Bots:               {len(bots)} accounts, {bots.total()} items (check for people caught by mistake)")
    for name, n in sorted(bots.items(), key=lambda b: (-b[1], b[0].lower())):
        print(f"    {name:<28}{n}")
    if output:
        print(f"  Date range:         {output[0]['created_utc'][:10]} to {output[-1]['created_utc'][:10]}")
    print(f"  Output:             {args.output}")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
