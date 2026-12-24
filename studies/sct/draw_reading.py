"""Draw the posts Eli reads to build the codebook: 100, then batches of 25 to continue with.

Random within 12 cells (posting level x period), taken in turn so the first 100 and every later batch
cover all of them. Longer items only, one per author, and no author who states an age under 18.
Writes items.jsonl, which holds patient text: keep it out of Git.

    uv run python studies/sct/draw_reading.py --db data/sct/<database>.db --out data/sct/reading
"""
import argparse
import json
import random
from collections import Counter
from pathlib import Path

from sct_data import LEVELS, PERIODS, STATED_MINOR, clean_text, read_only, usable_items

FIRST, BATCH = 100, 25


def draw(items: list[dict], *, seed: int, min_chars: int, batches: int) -> tuple[list[dict], int]:
    """(the items in reading order, how many authors were left out for stating an age under 18)."""
    minors = {i["user_id"] for i in items if STATED_MINOR.search(i["text"])}
    rng = random.Random(seed)
    cells = {(level, period): [] for period in PERIODS for level in LEVELS}
    for item in items:
        if len(item["text"]) >= min_chars and item["user_id"] not in minors:
            cells[item["level"], item["period"]].append(item)
    for cell in cells.values():
        rng.shuffle(cell)
    chosen, authors, wanted = [], set(), FIRST + batches * BATCH
    while len(chosen) < wanted and any(cells.values()):
        order = list(cells)
        rng.shuffle(order)
        for key in order:
            while cells[key] and cells[key][-1]["user_id"] in authors:
                cells[key].pop()
            if cells[key]:
                chosen.append(cells[key].pop())
                authors.add(chosen[-1]["user_id"])
    return chosen[:wanted], len(minors)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--min-chars", type=int, default=500)
    parser.add_argument("--batches", type=int, default=12, help="Batches of 25 to have ready after the first 100")
    args = parser.parse_args()
    out = args.out / "items.jsonl"
    if out.exists():
        parser.error(f"{out} exists: a new draw would not match what has been read")
    with read_only(args.db) as conn:
        chosen, minors = draw(usable_items(conn), seed=args.seed, min_chars=args.min_chars, batches=args.batches)
        parents = {}
        for item in chosen:
            row = conn.execute("SELECT title, body_text FROM posts WHERE post_id = ?", (item["parent_id"],)).fetchone()
            parents[item["post_id"]] = "\n\n".join(filter(None, map(clean_text, row))) if row else ""
    args.out.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps({key: item[key] for key in ("post_id", "user_id", "level", "period", "text")}
                                      | {"replying_to": parents[item["post_id"]]}, ensure_ascii=False) + "\n" for item in chosen))
    manifest = {"db": args.db.name, "seed": args.seed, "min_chars": args.min_chars, "items": len(chosen),
                "authors_left_out_for_age": minors,
                "first_100": {f"{l} items, {p}": n for (l, p), n in sorted(Counter((i["level"], i["period"]) for i in chosen[:FIRST]).items())}}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
