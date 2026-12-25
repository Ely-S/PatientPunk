#!/usr/bin/env python3
"""
run_labels_pipeline.py — Label every post in a database with a codebook, each label with a quote.

Usage:
    python src/run_labels_pipeline.py --db data/posts.db --codebook codebook.toml

The codebook is TOML, one table per label:
    [[label]]
    name = "daydreams"
    group = "symptom"
    means = "The author says they daydream."
    not = "Wishing or planning."          # optional
    example = "I daydream all day."       # optional, invented
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.labels import run_labels  # noqa: E402
from utilities import MODEL_FAST, get_client, log  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Label posts with a codebook")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--codebook", required=True, type=Path, help="TOML file of [[label]] tables")
    parser.add_argument("--model", default=MODEL_FAST)
    parser.add_argument("--batch-size", type=int, default=20, help="Posts per call (default 20)")
    parser.add_argument("--passes", type=int, default=1, help="Times to read each post, keeping every label found (default 1)")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=None, help="Label only the first N posts")
    args = parser.parse_args()
    s, quote_drops = run_labels(get_client(), args.db, args.codebook, model=args.model, workers=args.workers,
                                batch_size=args.batch_size, limit=args.limit, passes=args.passes)
    log.info(f"Run {s.run_id}: {s.reports} posts read, {s.reports_with_rows} with labels, {s.rows} labels, "
             f"{s.failed} failed, {s.dropped} invalid labels dropped, {quote_drops} quotes not in the post")


if __name__ == "__main__":
    main()
