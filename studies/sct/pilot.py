"""The pilot: choose its authors and posts, draw what Eli codes, and score the model against that.

    pilot.py corpus  --db <corpus> --reading data/sct/reading --out data/sct/pilot       # makes pilot.db
    run_extraction.py --db data/sct/pilot/pilot.db ...                                   # the model reads it
    pilot.py draw    --dir data/sct/pilot --codebook <codebook>                          # posts and authors to code
    coding_page.py   --dir data/sct/pilot --codebook <codebook>                          # Eli codes
    pilot.py score   --dir data/sct/pilot --codebook <codebook> [--repeat-db <second run>]

Nobody whose post was read for the codebook is in it. How the sample can stand for more than itself: pilot.db holds
a random draw of posts that name one of the drugs (or answer one that does) and a random draw of the rest. Eli codes
posts picked with known chances from those the model or a keyword list flagged, so each carries a weight, and a few
random ones that neither flagged, which show what both missed.
"""
import argparse
import json
import math
import random
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from authors import CDS_GROUPS, COUNTED, DRUGS, Effect, cds_domains, load_authors, load_codebook, treatment_outcome
from sct_data import DELETED_USER_ID, LEVELS, STATED_MINOR, read_only, usable_items
from utilities.alias_matching import compile_alias_pattern

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261225
POOL = {"drug": 1200, "other": 1200}   # posts the model reads, by whether they name a main drug
AUDIT_AUTHORS, AUDIT_MIN_DRUG = 50, 25
FLAGGED, RANDOM_POSTS = 250, 50         # posts Eli codes
MIN_ALPHA, MIN_SCORE, MIN_TRUE = 0.67, 0.80, 30


# ── Choosing the pilot's posts ───────────────────────────────────────────────

def drug_posts(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """{drug: posts that name it, or directly answer one that does}, the posts the treatment step can see."""
    rows = conn.execute("SELECT post_id, parent_id, coalesce(title, '') || ' ' || body_text FROM posts").fetchall()
    found = {}
    for drug in DRUGS:
        pattern = compile_alias_pattern((ROOT / "drug_files" / f"{drug}.txt").read_text().splitlines())
        named = {post_id for post_id, _, text in rows if pattern.search(text)}
        found[drug] = named | {post_id for post_id, parent, _ in rows if parent in named}
    return found


def read_authors(reading: Path) -> set[str]:
    """Authors of the items Eli read for the codebook."""
    read = {json.loads(line).get("post_id") for line in (reading / "log.jsonl").read_text().splitlines()}
    return {i["user_id"] for i in map(json.loads, (reading / "items.jsonl").read_text().splitlines()) if i["post_id"] in read}


def choose(items: list[dict], drugs: dict[str, set[str]], excluded: set[str], rng: random.Random) -> tuple[list[str], dict[str, dict]]:
    """(audit authors, {pooled post: its stratum and chance of being pooled})."""
    excluded = excluded | {i["user_id"] for i in items if STATED_MINOR.search(i["text"])}
    items = [i for i in items if i["user_id"] not in excluded]
    named = set().union(*drugs.values())
    levels = {i["user_id"]: i["level"] for i in items}
    on_drug = {i["user_id"] for i in items if i["post_id"] in named}
    audit = []
    for n, lvl in enumerate(LEVELS):
        size = AUDIT_AUTHORS // 4 + (n < AUDIT_AUTHORS % 4)
        for group, k in ((on_drug, math.ceil(size * AUDIT_MIN_DRUG / AUDIT_AUTHORS)), (None, size)):
            people = sorted(u for u, l in levels.items() if l == lvl and u not in audit and (group is None or u in group))
            have = sum(levels[u] == lvl for u in audit)
            audit += rng.sample(people, min(len(people), max(0, k - have)))
    pool = {}
    for stratum, size in POOL.items():
        ids = sorted(i["post_id"] for i in items if (i["post_id"] in named) == (stratum == "drug") and i["user_id"] not in audit)
        chosen = rng.sample(ids, min(size, len(ids)))
        pool |= {post_id: {"stratum": stratum, "chance": len(chosen) / len(ids)} for post_id in chosen}
    return audit, pool


def corpus(db: Path, reading: Path, out: Path) -> None:
    """pilot.db: the pilot's posts, and the posts they answer as context under the "deleted" account."""
    out.mkdir(parents=True, exist_ok=True)
    target = out / "pilot.db"
    if target.exists():
        sys.exit(f"{target} exists: the pilot is drawn once")
    with read_only(db) as conn:
        items = usable_items(conn)
        audit, pool = choose(items, drug_posts(conn), read_authors(reading), random.Random(SEED))
        with sqlite3.connect(out / "building.db") as copy:
            conn.backup(copy)
            keep = set(pool) | {i["post_id"] for i in items if i["user_id"] in set(audit)}
            copy.execute("CREATE TEMP TABLE keep (post_id TEXT PRIMARY KEY)")
            copy.executemany("INSERT INTO keep VALUES (?)", [(p,) for p in sorted(keep)])
            copy.execute("CREATE TEMP TABLE context AS SELECT DISTINCT parent_id AS post_id FROM posts WHERE parent_id IS NOT NULL "
                         "AND post_id IN (SELECT post_id FROM keep) AND parent_id NOT IN (SELECT post_id FROM keep)")
            copy.execute("INSERT OR IGNORE INTO users (user_id, source_subreddit, scraped_at) VALUES (?, 'SCT', 0)", (DELETED_USER_ID,))
            copy.execute("UPDATE posts SET user_id = ? WHERE post_id IN (SELECT post_id FROM context)", (DELETED_USER_ID,))
            copy.execute("DELETE FROM posts WHERE post_id NOT IN (SELECT post_id FROM keep UNION SELECT post_id FROM context)")
            copy.execute("UPDATE posts SET parent_id = NULL WHERE parent_id NOT IN (SELECT post_id FROM posts)")
            copy.execute("DELETE FROM users WHERE user_id NOT IN (SELECT user_id FROM posts)")
            copy.commit()
            copy.execute("VACUUM")
        copy.close()
    shutil.move(out / "building.db", target)
    (out / "design.json").write_text(json.dumps({"seed": SEED, "audit_authors": audit, "pool": pool}, indent=1) + "\n")
    print(f"{target}: {len(pool)} pooled posts, {len(audit)} audit authors with {len(keep) - len(pool)} posts")


# ── What a post says, in the terms that are scored ───────────────────────────

def fields_for(groups: dict[str, str]) -> list[str]:
    """What the pilot validates: status, the three symptom groups, every other label, drug use and direction."""
    single = [l for l, g in groups.items() if g not in CDS_GROUPS]
    return single + [f"any {g} symptom" for g in CDS_GROUPS] + [f"took {d}" for d in DRUGS] + ["CDS-symptom effect", "improved", "not improved"]


def facts(labels: set[str], took: dict[str, str | None], groups: dict[str, str]) -> set[str]:
    """The fields true of one post, from its reported labels and {drug taken: its outcome}."""
    true = {l for l in labels if groups.get(l) not in (None, *CDS_GROUPS)} | {f"any {groups[l]} symptom" for l in labels if groups.get(l) in CDS_GROUPS}
    true |= {f"took {drug}" for drug in took}
    results = [r for r in took.values() if r in COUNTED]
    return true | ({"CDS-symptom effect"} if results else set()) | {"improved" if r == "improved" else "not improved" for r in results}


def model_facts(conn: sqlite3.Connection, groups: dict[str, str]) -> dict[str, set[str]]:
    """facts() for every post the model labelled, one post at a time."""
    labels, effects = defaultdict(set), defaultdict(lambda: defaultdict(list))
    for post_id, label in conn.execute("SELECT post_id, label FROM post_labels_latest WHERE stance = 'reports'"):
        labels[post_id].add(label)
    for post_id, drug in conn.execute("SELECT post_id, lower(canonical_name) FROM treatment_reports JOIN treatment ON id = drug_id"):
        effects[post_id][drug]  # taken, even with no effect stated
    for post_id, drug, *e in conn.execute(
            "SELECT tr.post_id, lower(t.canonical_name), e.domain, e.direction, e.attribution, e.after_stopping FROM report_effects_latest_all e "
            "JOIN treatment_reports tr USING (report_id) JOIN treatment t ON t.id = tr.drug_id"):
        effects[post_id][drug].append(Effect(e[0], e[1], e[2], bool(e[3])))
    cds = cds_domains(groups)
    read = [p for (p,) in conn.execute("SELECT DISTINCT post_id FROM post_runs JOIN extraction_runs USING (run_id) WHERE extraction_type = 'post_labels'")]
    return {p: facts(labels[p], {d: treatment_outcome(e, cds).result for d, e in effects[p].items() if d in DRUGS}, groups) for p in read}


# ── Drawing what Eli codes ───────────────────────────────────────────────────

KEYWORDS = {"says they have CDS": r"\b(?:sct|cds|sluggish cognitive|cognitive disengagement)\b", "any daydreaming symptom": r"daydream|zon(?:e|ed|ing) out|spac(?:e|ed|ing) out|in my (?:own )?head|haze|star(?:e|ing) (?:at|into)",
            "any mental confusion symptom": r"train of thought|confus|slow(?:ly)? (?:think|process)|process(?:ing)? (?:speed|slow)|find(?:ing)? (?:the )?words|jumbled",
            "any low activity symptom": r"tired|fatigue|exhaust|sleepy|drows|letharg|sluggish|no energy"}


def pick(flags: dict[str, set[str]], chances: dict[str, float], size: int, rng: random.Random) -> dict[str, float]:
    """{post: its overall chance of being picked}. A post's chance is set by its rarest flag, so every field gets
    about the same number of posts; systematic sampling then gives exactly those chances."""
    counts = Counter(f for found in flags.values() for f in found)
    size_of = {p: max(1 / counts[f] for f in found) for p, found in flags.items() if found}
    if len(size_of) <= size:
        return {p: chances[p] for p in size_of}
    certain: set[str] = set()
    while True:  # a chance can't exceed 1: those posts are taken, and the rest share what is left
        rest = {p: s for p, s in size_of.items() if p not in certain}
        scale = (size - len(certain)) / sum(rest.values())
        over = {p for p, s in rest.items() if s * scale >= 1}
        if not over:
            break
        certain |= over
    order = sorted(rest)
    rng.shuffle(order)
    picked, total, point = {p: chances[p] for p in certain}, 0.0, rng.random()
    for p in order:
        total += rest[p] * scale
        if total > point:
            picked[p] = rest[p] * scale * chances[p]
            point += 1
    return picked


def draw(folder: Path, codebook: Path) -> None:
    """items.jsonl: posts in random order, then audit authors' posts. The reason a post was picked is kept apart."""
    out = folder / "items.jsonl"
    if out.exists():
        sys.exit(f"{out} exists: the sample is drawn once")
    groups, _ = load_codebook(codebook)
    design, rng = json.loads((folder / "design.json").read_text()), random.Random(SEED + 1)
    pool = design["pool"]
    with read_only(folder / "pilot.db") as conn:
        found = model_facts(conn, groups)
        minors = {u for (u,) in conn.execute("SELECT user_id FROM user_profiles_latest WHERE ever_minor = 1")}
        texts = {i["post_id"]: i for i in usable_items(conn) if i["user_id"] not in minors}
        parents = {p: " ".join(filter(None, (t, b))) for p, t, b in conn.execute(
            "SELECT c.post_id, p.title, p.body_text FROM posts c JOIN posts p ON p.post_id = c.parent_id WHERE c.user_id != ?", (DELETED_USER_ID,))}
        named = drug_posts(conn)
    ids = sorted(p for p in pool if p in texts and p in found)
    flags = {p: found[p] | {f for f, words in KEYWORDS.items() if re.search(words, texts[p]["text"], re.IGNORECASE)}
             | {f"took {d}" for d in DRUGS if p in named[d]} for p in ids}
    picked = pick(flags, {p: pool[p]["chance"] for p in ids}, FLAGGED, rng)
    unflagged = [p for p in ids if not flags[p]]
    loose = rng.sample(unflagged, min(RANDOM_POSTS, len(unflagged)))
    posts = [*picked, *loose]
    rng.shuffle(posts)
    entry = lambda p, **extra: {"post_id": p, "text": texts[p]["text"], "replying_to": parents.get(p, ""), **extra}  # noqa: E731
    audit = [u for u in design["audit_authors"] if u not in minors]
    people = [{"author": n, "posts": [entry(p) for p in sorted((p for p, i in texts.items() if i["user_id"] == u), key=lambda p: texts[p]["post_date"])]}
              for n, u in enumerate(audit, 1)]
    out.write_text("".join(json.dumps(entry(p), ensure_ascii=False) + "\n" for p in posts))
    (folder / "authors.jsonl").write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in people))
    (folder / "weights.json").write_text(json.dumps({"weights": {p: 1 / chance for p, chance in picked.items()}, "random": loose, "audit": audit}) + "\n")
    print(f"{len(picked)} flagged and {len(loose)} random posts, {len(people)} authors with {sum(len(p['posts']) for p in people)} posts")


# ── Scoring ──────────────────────────────────────────────────────────────────

def alpha(first: list[bool], second: list[bool]) -> float | None:
    """Krippendorff's alpha for one yes/no field coded twice; None when every answer is the same."""
    n, yes = 2 * len(first), sum(first) + sum(second)
    if not 0 < yes < n:
        return None
    return 1 - (n - 1) * 2 * sum(a != b for a, b in zip(first, second)) / (2 * yes * (n - yes))


def weighted_share(hits: list[tuple[bool, float]]) -> dict | None:
    """The weighted share of hits with a 95% Wilson interval on the effective sample size."""
    if not hits:
        return None
    ok, w = np.array([h for h, _ in hits], float), np.array([w for _, w in hits])
    p, n, z = float((ok * w).sum() / w.sum()), float(w.sum() ** 2 / (w ** 2).sum()), 1.96
    mid, half = (p + z * z / 2 / n) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / (1 + z * z / n)
    return {"value": round(p, 3), "low": round(max(0.0, mid - half), 3), "high": round(min(1.0, mid + half), 3), "posts": len(hits)}


def score_fields(fields: list[str], eli: dict[str, set[str]], model: dict[str, set[str]], weights: dict[str, float], loose: list[str],
                 recoded: dict[str, set[str]]) -> dict[str, dict]:
    report = {}
    for f in fields:
        coded = [p for p in weights if p in eli]
        precision = weighted_share([(f in eli[p], weights[p]) for p in coded if f in model[p]])
        recall = weighted_share([(f in model[p], weights[p]) for p in coded if f in eli[p]])
        twice = [p for p in recoded if p in eli]
        agreement = alpha([f in eli[p] for p in twice], [f in recoded[p] for p in twice]) if twice else None
        true = sum(f in eli[p] for p in coded)
        passed = bool(precision and recall and agreement is not None and agreement >= MIN_ALPHA
                      and precision["value"] >= MIN_SCORE and recall["value"] >= MIN_SCORE)
        report[f] = {"result": "not validated: too few examples" if true < MIN_TRUE else "coded once so far" if not twice
                     else "passes" if passed else "fails", "true_examples": true, "precision": precision, "recall": recall,
                     "self_agreement": None if agreement is None else round(agreement, 3),
                     "random_posts": {"coded": sum(p in eli for p in loose), "model_missed": sum(f in eli[p] and f not in model[p] for p in loose if p in eli)}}
    return report


def direction_accuracy(eli: dict, model: dict, weights: dict[str, float]) -> dict | None:
    """What analysis.py's --accuracy takes: of the posts both say report a CDS-symptom effect, how often the model agrees on improved."""
    both = [p for p in weights if p in eli and "CDS-symptom effect" in eli[p] & model[p]]
    good = weighted_share([("improved" in model[p], weights[p]) for p in both if "improved" in eli[p]])
    rest = weighted_share([("improved" not in model[p], weights[p]) for p in both if "improved" not in eli[p]])
    return {"improved_recall": good["value"], "not_improved_recall": rest["value"]} if good and rest else None


def changed(first: dict[str, set[str]], second: dict[str, set[str]], fields: list[str]) -> dict:
    """How often a second run of the model gives a post a different answer."""
    both = sorted(first.keys() & second.keys())
    per = {f: sum((f in first[p]) != (f in second[p]) for p in both) for f in fields}
    return {"posts": len(both), "posts_with_any_change": sum(bool((first[p] ^ second[p]) & set(fields)) for p in both), "by_field": {f: n for f, n in per.items() if n}}


def coded_facts(path: Path, kind: str, groups: dict[str, str]) -> dict[str, set[str]]:
    """facts() from the coding page's log; a post coded again under the same kind keeps its last answer."""
    events = map(json.loads, path.read_text().splitlines()) if path.exists() else []
    return {e["post_id"]: facts(set(e["labels"]), e["took"], groups) for e in events if e["kind"] == kind}


def score(folder: Path, codebook: Path, repeat_db: Path | None) -> None:
    groups, _ = load_codebook(codebook)
    fields, drawn = fields_for(groups), json.loads((folder / "weights.json").read_text())
    with read_only(folder / "pilot.db") as conn:
        model = model_facts(conn, groups)
        people = load_authors(conn, groups)
    eli, again = (coded_facts(folder / "codes.jsonl", kind, groups) for kind in ("coded", "recoded"))
    report = {"fields": score_fields(fields, eli, model, drawn["weights"], drawn["random"], again)}
    if accuracy := direction_accuracy(eli, model, drawn["weights"]):
        (folder / "accuracy.json").write_text(json.dumps(accuracy) + "\n")
    if repeat_db:
        with read_only(repeat_db) as conn:
            report["second_run"] = changed(model, model_facts(conn, groups), fields)
    mismatches = []
    for e in (json.loads(l) for l in (folder / "codes.jsonl").read_text().splitlines()):
        if e["kind"] == "author":
            a = people.get(drawn["audit"][e["author"] - 1])
            got = {"status": a.status if a else "left out", "labels": sorted(a.labels) if a else [], "took": {d: o.result for d, o in a.outcomes.items()} if a else {}}
            want = {"status": e["status"], "labels": sorted(e["labels"]), "took": e["took"]}
            mismatches += [{"author": e["author"], "what": k, "eli": want[k], "model": got[k]} for k in want if want[k] != got[k]]
    report["author_mismatches"] = mismatches
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    for f, r in report["fields"].items():
        p, c = ((r[k] or {}).get("value", "-") for k in ("precision", "recall"))
        print(f"{f:45} {r['result']:32} true {r['true_examples']:>3}  precision {p}  recall {c}  agreement {r['self_agreement']}")
    print(f"{len(mismatches)} author mismatches to trace; full report in {folder / 'report.json'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("corpus")
    c.add_argument("--db", required=True, type=Path)
    c.add_argument("--reading", required=True, type=Path)
    c.add_argument("--out", required=True, type=Path)
    for name in ("draw", "score"):
        p = sub.add_parser(name)
        p.add_argument("--dir", required=True, type=Path)
        p.add_argument("--codebook", required=True, type=Path)
    p.add_argument("--repeat-db", type=Path, help="pilot.db as a second run of the model filled it")
    args = parser.parse_args()
    if args.command == "corpus":
        corpus(args.db, args.reading, args.out)
    elif args.command == "draw":
        draw(args.dir, args.codebook)
    else:
        score(args.dir, args.codebook, args.repeat_db)


if __name__ == "__main__":
    main()
