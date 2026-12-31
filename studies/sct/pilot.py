"""The pilot: choose its authors and posts, draw what Eli codes, and score the model against that.

    pilot.py corpus  --db <corpus> --reading data/sct/reading --out data/sct/pilot       # makes pilot.db
    run_extraction.py --db data/sct/pilot/pilot.db ...                                   # the model reads it
    pilot.py draw    --dir data/sct/pilot --codebook <codebook>                          # posts and authors to code
    coding_page.py   --dir data/sct/pilot --codebook <codebook>                          # Eli codes
    pilot.py check-sample --dir data/sct/pilot --codebook <codebook>                     # 50 drug posts for ask_model.py check
    pilot.py score   --dir data/sct/pilot --codebook <codebook>

When a model coded the pilot, a person can code some of the same posts, to check the extraction and that model:
    pilot.py hand-draw  --from data/sct/pilot --dir data/sct/pilot_by_hand --codebook <codebook>
    coding_page.py      --dir data/sct/pilot_by_hand --codebook <codebook>
    pilot.py hand-score --from data/sct/pilot --dir data/sct/pilot_by_hand --codebook <codebook>     # at any point

After changing a prompt or the codebook, test on people the first pilot never touched:
    pilot.py corpus  --db <corpus> --reading data/sct/reading --out data/sct/pilot_2 --after data/sct/pilot --pool 2000

Nobody whose post was drawn for the codebook reading is in it. How the sample can stand for more than itself: pilot.db holds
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
import sct_data
from authors import (CDS_GROUPS, COUNTED, DRUGS, HAS, NOT, NOT_STATED, SUSPECTS, Effect, cds_domains, cds_status, load_authors, load_codebook,
                     treatment_outcome)
from sct_data import DELETED_USER_ID, LEVELS, STATED_MINOR, read_only, usable_items
from utilities.alias_matching import compile_alias_pattern

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261225
POOL = {"drug": 1200, "other": 1200}   # posts the model reads, by whether they name a main drug
AUDIT_AUTHORS, AUDIT_MIN_DRUG = 50, 25
FLAGGED, RANDOM_POSTS = 900, 100        # posts to code: enough for most fields to have 30 examples
CHECKED = 50                            # posts with a drug report, for another model to check
BY_HAND, EITHER = 150, "says they have or suspects CDS"
MIN_ALPHA, MIN_SCORE, MIN_TRUE = 0.67, 0.80, 30
MIN_AGAIN = 100                          # posts to code twice before anything can pass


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


def pilot_authors(folder: Path) -> set[str]:
    """Everyone whose posts an earlier pilot used."""
    with read_only(folder / "pilot.db") as conn:
        return {u for (u,) in conn.execute("SELECT DISTINCT user_id FROM posts WHERE user_id != ?", (DELETED_USER_ID,))}


def read_authors(reading: Path) -> set[str]:
    """Authors of every item drawn for the codebook reading, read yet or not."""
    return {json.loads(line)["user_id"] for line in (reading / "items.jsonl").read_text().splitlines()}


def choose(items: list[dict], drugs: dict[str, set[str]], excluded: set[str], rng: random.Random, sizes: dict[str, int] = POOL) -> tuple[list[str], dict[str, dict]]:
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
    for stratum, size in sizes.items():
        ids = sorted(i["post_id"] for i in items if (i["post_id"] in named) == (stratum == "drug") and i["user_id"] not in audit)
        chosen = rng.sample(ids, min(size, len(ids)))
        pool |= {post_id: {"stratum": stratum, "chance": len(chosen) / len(ids)} for post_id in chosen}
    return audit, pool


def keep_only(copy: sqlite3.Connection, keep: set[str]) -> None:
    """Cut a copied database down to ``keep`` and the posts they answer, those as context under "deleted"."""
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


def corpus(db: Path, reading: Path, out: Path, after: tuple[Path, ...] = (), size: int | None = None) -> None:
    """pilot.db: the pilot's posts, and the posts they answer as context under the "deleted" account."""
    out.mkdir(parents=True, exist_ok=True)
    target = out / "pilot.db"
    if target.exists():
        sys.exit(f"{target} exists: the pilot is drawn once")
    seed = SEED + 100 * len(after)
    excluded = read_authors(reading).union(*map(pilot_authors, after))
    with read_only(db) as conn:
        items = usable_items(conn)
        audit, pool = choose(items, drug_posts(conn), excluded, random.Random(seed), dict.fromkeys(POOL, size) if size else POOL)
        with sqlite3.connect(out / "building.db") as copy:
            conn.backup(copy)
            keep = set(pool) | {i["post_id"] for i in items if i["user_id"] in set(audit)}
            keep_only(copy, keep)
        copy.close()
    shutil.move(out / "building.db", target)
    (out / "design.json").write_text(json.dumps({"seed": seed, "audit_authors": audit, "pool": pool}, indent=1) + "\n")
    print(f"{target}: {len(pool)} pooled posts, {len(audit)} audit authors with {len(keep) - len(pool)} posts")


# ── What a post says, in the terms that are scored ───────────────────────────

def fields_for(groups: dict[str, str]) -> list[str]:
    """What the pilot validates: status, every label, the three symptom groups, drug use and direction."""
    return [*groups, *(f"any {g} symptom" for g in CDS_GROUPS), *(f"took {d}" for d in DRUGS), "CDS-symptom effect", "improved", "not improved",
            *COUNTED[1:]]


POOLED = {"CDS-symptom effect": COUNTED, "not improved": COUNTED[1:], **{result: (result,) for result in COUNTED}}


def facts(stances: dict[str, str], took: dict[str, str], groups: dict[str, str]) -> set[str]:
    """What is true of one post, from {label: stance} and {drug taken: its outcome}. Status is worked out as in the
    analysis, and a result always names its drug, so the right result on the wrong drug is an error."""
    true = {l for l, stance in stances.items() if stance == "reports" and groups.get(l) not in (None, "status")}
    true |= {f"any {groups[l]} symptom" for l in true if groups[l] in CDS_GROUPS}
    status = cds_status([(0, "", stances)])
    return (true | ({status} - {NOT_STATED}) | {f"took {drug}" for drug in took}
            | {f"{result} on {drug}" for drug, result in took.items() if result in COUNTED})


def answers(field: str, true: set[str]) -> list[bool]:
    """A field's yes or no for one post; one per drug for a field about results."""
    return [any(f"{r} on {d}" in true for r in POOLED[field]) for d in DRUGS] if field in POOLED else [field in true]


def sampling_flags(true: set[str], groups: dict[str, str]) -> set[str]:
    """The flags a post is drawn by: symptoms by group and results over all drugs, so no single symptom or
    drug-and-result pair is rare enough to take over the sample."""
    kept = {f for f in true if (groups[f] not in CDS_GROUPS if f in groups else " on " not in f)}
    return kept | {f for f in ("CDS-symptom effect", "improved", "not improved") if any(answers(f, true))}


def model_facts(conn: sqlite3.Connection, groups: dict[str, str]) -> dict[str, set[str]]:
    """facts() for every post the model read in full, one post at a time. A post with a drug report the effects step
    never read is left out: its result is unknown, not "no CDS symptom"."""
    labels, effects = defaultdict(dict), defaultdict(lambda: defaultdict(list))
    for post_id, label, stance in conn.execute("SELECT post_id, label, stance FROM post_labels_latest"):
        labels[post_id][label] = stance
    for post_id, drug in conn.execute("SELECT post_id, lower(canonical_name) FROM treatment_reports JOIN treatment ON id = drug_id"):
        effects[post_id][drug]  # taken, even with no effect stated
    for post_id, drug, *e in conn.execute(
            "SELECT tr.post_id, lower(t.canonical_name), e.domain, e.direction, e.attribution, e.after_stopping FROM report_effects_latest_all e "
            "JOIN treatment_reports tr USING (report_id) JOIN treatment t ON t.id = tr.drug_id"):
        effects[post_id][drug].append(Effect(e[0], e[1], e[2], bool(e[3])))
    unread = {p for p, drug in conn.execute(
        "SELECT tr.post_id, lower(t.canonical_name) FROM treatment_reports tr JOIN treatment t ON t.id = tr.drug_id GROUP BY tr.post_id, tr.drug_id "
        "HAVING MAX(tr.report_id) NOT IN (SELECT report_id FROM report_runs JOIN extraction_runs USING (run_id) WHERE extraction_type = 'report_effects')")
        if drug in DRUGS}
    cds = cds_domains(groups)
    read = [p for (p,) in conn.execute("SELECT DISTINCT post_id FROM post_runs JOIN extraction_runs USING (run_id) WHERE extraction_type = 'post_labels'")]
    return {p: facts(labels[p], {d: treatment_outcome(e, cds).result for d, e in effects[p].items() if d in DRUGS}, groups) for p in read if p not in unread}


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
    picked, total, point = {p: chances[p] for p in sorted(certain)}, 0.0, rng.random()
    for p in order:
        total += rest[p] * scale
        if total > point:
            picked[p] = rest[p] * scale * chances[p]
            point += 1
    return picked


def draw(folder: Path, codebook: Path, size: int = FLAGGED) -> None:
    """items.jsonl: posts in random order, then audit authors' posts. The reason a post was picked is kept apart."""
    out = folder / "items.jsonl"
    if out.exists():
        sys.exit(f"{out} exists: the sample is drawn once")
    groups, _ = load_codebook(codebook)
    design = json.loads((folder / "design.json").read_text())
    pool, rng = design["pool"], random.Random(design["seed"] + 1)
    with read_only(folder / "pilot.db") as conn:
        sct_data.require_complete(conn, DRUGS)
        found = model_facts(conn, groups)
        minors = sct_data.minors(conn)
        texts = {i["post_id"]: i for i in usable_items(conn) if i["user_id"] not in minors}
        parents = {p: " ".join(filter(None, (t, b))) for p, t, b in conn.execute(
            "SELECT c.post_id, p.title, p.body_text FROM posts c JOIN posts p ON p.post_id = c.parent_id WHERE c.user_id != ?", (DELETED_USER_ID,))}
        named = drug_posts(conn)
    ids = sorted(p for p in pool if p in texts and p in found)
    flags = {p: sampling_flags(found[p], groups) | {f for f, words in KEYWORDS.items() if re.search(words, texts[p]["text"], re.IGNORECASE)}
             | {f"took {d}" for d in DRUGS if p in named[d]} for p in ids}
    picked = pick(flags, {p: pool[p]["chance"] for p in ids}, size, rng)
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


def check_sample(folder: Path, codebook: Path) -> None:
    """drug_check.json: CHECKED of the coded posts with a drug report, spread over the drugs and what the extraction says
    each did, for ask_model.py check. Chances are known, so the scores can stand for every flagged post with a report."""
    out = folder / "drug_check.json"
    if out.exists():
        sys.exit(f"{out} exists: the check is drawn once")
    groups, _ = load_codebook(codebook)
    weights = json.loads((folder / "weights.json").read_text())["weights"]
    with read_only(folder / "pilot.db") as conn:
        found = model_facts(conn, groups)
    kind = lambda p, d: "improved" if f"improved on {d}" in found[p] else "not improved" if any(f"{r} on {d}" in found[p] for r in COUNTED) else "no CDS effect"  # noqa: E731
    flags = {p: {f"{d}: {kind(p, d)}" for d in DRUGS if f"took {d}" in found[p]} for p in sorted(weights)}
    flags = {p: f for p, f in flags.items() if f}
    picked = pick(flags, {p: 1 / weights[p] for p in flags}, CHECKED, random.Random(json.loads((folder / "design.json").read_text())["seed"] + 3))
    out.write_text(json.dumps({"weights": {p: 1 / chance for p, chance in picked.items()}}) + "\n")
    print(f"{len(picked)} of {len(flags)} posts with a drug report")


# ── Scoring ──────────────────────────────────────────────────────────────────

def alpha(first: list[bool], second: list[bool]) -> float | None:
    """Krippendorff's alpha for one yes/no field coded twice; None when every answer is the same."""
    n, yes = 2 * len(first), sum(first) + sum(second)
    if not 0 < yes < n:
        return None
    return 1 - (n - 1) * 2 * sum(a != b for a, b in zip(first, second)) / (2 * yes * (n - yes))


def weighted_share(hits: list[tuple[bool, float]]) -> dict | None:
    """The weighted share of hits with an approximate 95% Wilson interval on the effective sample size. The share is
    rounded down, so that 0.7996 can't pass a mark of 0.80."""
    if not hits:
        return None
    ok, w = np.array([h for h, _ in hits], float), np.array([w for _, w in hits])
    p, n, z = float((ok * w).sum() / w.sum()), float(w.sum() ** 2 / (w ** 2).sum()), 1.96
    mid, half = (p + z * z / 2 / n) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / (1 + z * z / n)
    return {"value": math.floor(p * 1000 + 1e-6) / 1000, "low": round(max(0.0, mid - half), 3), "high": round(min(1.0, mid + half), 3), "posts": len(hits)}


def score_fields(groups: dict[str, str], eli: dict[str, set[str]], model: dict[str, set[str]], weights: dict[str, float], loose: list[str],
                 recoded: dict[str, set[str]]) -> dict[str, dict]:
    """Each field's precision, recall and self-agreement. Every weighted, coded post must have been read by the model."""
    if unread := [p for p in (*weights, *loose) if p in eli and p not in model]:
        sys.exit(f"the model has not read {len(unread)} of the coded posts")
    report = {}
    for f in fields_for(groups):
        pairs = [(e, m, weights[p]) for p in weights if p in eli for e, m in zip(answers(f, eli[p]), answers(f, model[p]))]
        precision = weighted_share([(e, w) for e, m, w in pairs if m])
        recall = weighted_share([(m, w) for e, m, w in pairs if e])
        twice = [pair for p in recoded if p in eli for pair in zip(answers(f, eli[p]), answers(f, recoded[p]))]
        agreement = alpha([a for a, _ in twice], [b for _, b in twice]) if twice else None
        true = sum(e for e, _, _ in pairs)
        passed = bool(precision and recall and agreement is not None and agreement >= MIN_ALPHA
                      and precision["value"] >= MIN_SCORE and recall["value"] >= MIN_SCORE)
        few = "too few examples to judge" if groups.get(f) in CDS_GROUPS else "not validated: too few examples"
        report[f] = {"result": few if true < MIN_TRUE else "coded once so far" if not twice
                     else "passes" if passed else "fails", "true_examples": true, "precision": precision, "recall": recall,
                     "self_agreement": None if agreement is None else round(agreement, 3),
                     "random_posts": {"coded": sum(p in eli for p in loose),
                                      "model_missed": sum(e and not m for p in loose if p in eli for e, m in zip(answers(f, eli[p]), answers(f, model[p])))}}
    return report


def direction_accuracy(eli: dict, model: dict, weights: dict[str, float]) -> dict | None:
    """What analysis.py's --accuracy takes: where both say one drug changed CDS symptoms, how often the model agrees on improved."""
    both = [(e, m, weights[p]) for p in weights if p in eli
            for known, agreed, e, m in zip(*(answers(f, true) for f in ("CDS-symptom effect", "improved") for true in (eli[p], model[p]))) if known and agreed]
    good = weighted_share([(m, w) for e, m, w in both if e])
    rest = weighted_share([(not m, w) for e, m, w in both if not e])
    return {"improved_recall": good["value"], "not_improved_recall": rest["value"]} if good and rest else None


def compare_drugs(truth: dict[str, set[str]], other: dict[str, set[str]], weights: dict[str, float]) -> dict:
    """How another coder's drug answers hold up against ``truth``. "same result" is over each drug either says was taken."""
    out = {}
    for f in (*(f"took {d}" for d in DRUGS), "CDS-symptom effect", "improved", "not improved"):
        pairs = [(t, o, weights[p]) for p in weights for t, o in zip(answers(f, truth[p]), answers(f, other[p]))]
        out[f] = {"true_examples": sum(t for t, _, _ in pairs), "precision": weighted_share([(t, w) for t, o, w in pairs if o]),
                  "recall": weighted_share([(o, w) for t, o, w in pairs if t])}
    about = lambda true, d: {x for x in true if x.endswith(f" {d}")}  # noqa: E731  "took d", and its result if counted
    out["same result"] = weighted_share([(about(truth[p], d) == about(other[p], d), weights[p]) for p in weights for d in DRUGS
                                         if about(truth[p], d) or about(other[p], d)])
    return out


def author_mismatches(audited: list[dict], people: dict, audit: list[str]) -> list[dict]:
    """Where the coder's answer for an author differs from the model's. The model leaves out only authors it says
    don't have CDS, so their other answers aren't compared."""
    found = []
    for e in audited:
        a = people.get(audit[e["author"] - 1])
        want = {"status": e["status"], "labels": sorted(set(e["labels"])), "took": e["took"]}
        got = {"status": a.status, "labels": sorted(a.labels), "took": {d: o.result for d, o in a.outcomes.items()}} if a else {"status": NOT}
        found += [{"author": e["author"], "what": k, "eli": want[k], "model": got[k]} for k in got if want[k] != got[k]]
    return found


def coded_facts(path: Path, kind: str, groups: dict[str, str]) -> dict[str, set[str]]:
    """facts() from the coding page's log; a post coded again under the same kind keeps its last answer."""
    events = map(json.loads, path.read_text().splitlines()) if path.exists() else []
    return {e["post_id"]: facts(dict.fromkeys(e["labels"], "reports"), e["took"], groups) for e in events if e["kind"] == kind}


def score(folder: Path, codebook: Path) -> None:
    groups, _ = load_codebook(codebook)
    drawn = json.loads((folder / "weights.json").read_text())
    with read_only(folder / "pilot.db") as conn:
        sct_data.require_complete(conn, DRUGS)
        model = model_facts(conn, groups)
        people = load_authors(conn, groups)
    eli, again = (coded_facts(folder / "codes.jsonl", kind, groups) for kind in ("coded", "recoded"))
    sample = [*drawn["weights"], *drawn["random"]]
    if missing := sum(p not in eli for p in sample):
        sys.exit(f"{missing} of the {len(sample)} drawn posts are not coded: a score needs the whole sample")
    if 0 < len(again) < (needed := min(MIN_AGAIN, len(sample))):
        sys.exit(f"only {len(again)} posts are coded twice: a score needs {needed}")
    report = {"fields": score_fields(groups, eli, model, drawn["weights"], drawn["random"], again)}
    if accuracy := direction_accuracy(eli, model, drawn["weights"]):
        (folder / "accuracy.json").write_text(json.dumps(accuracy) + "\n")
    if checked := [e for e in map(json.loads, (folder / "codes.jsonl").read_text().splitlines()) if e["kind"] == "checked"]:
        truth, chosen = {e["post_id"]: facts({}, e["took"], groups) for e in checked}, json.loads((folder / "drug_check.json").read_text())["weights"]
        report["drug_check"] = {"by": checked[0]["by"], "posts": len(checked), "extraction": compare_drugs(truth, model, chosen),
                                "coding": compare_drugs(truth, eli, chosen)}
    events = [json.loads(line) for line in (folder / "codes.jsonl").read_text().splitlines()]
    audited = [e for e in events if e["kind"] == "author"]
    mismatches = author_mismatches(audited, people, drawn["audit"])
    report |= {"authors_audited": len(audited), "author_mismatches": mismatches}
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    for f, r in report["fields"].items():
        p, c = ((r[k] or {}).get("value", "-") for k in ("precision", "recall"))
        print(f"{f:45} {r['result']:32} true {r['true_examples']:>3}  precision {p}  recall {c}  agreement {r['self_agreement']}")
    print(f"{len(mismatches)} author mismatches to trace; full report in {folder / 'report.json'}")


# ── A person coding some of the same posts ───────────────────────────────────

def with_either(found: dict[str, set[str]]) -> dict[str, set[str]]:
    return {p: true | {EITHER} if true & {HAS, SUSPECTS} else true for p, true in found.items()}


def hand_draw(source: Path, folder: Path, codebook: Path, size: int = BY_HAND) -> None:
    """``size`` of the pilot's flagged posts, in random order, spread over the main results and the posts with none of
    them, so that no post stands for hundreds. Every flagged post has a chance, and its new weight is its old one divided
    by that chance. The first posts of a random order are a random part of it, so stopping early scales all weights
    alike and changes no share."""
    if (folder / "items.jsonl").exists():
        sys.exit(f"{folder / 'items.jsonl'} exists: the sample is drawn once")
    groups, _ = load_codebook(codebook)
    weights, coded = json.loads((source / "weights.json").read_text())["weights"], coded_facts(source / "codes.jsonl", "coded", groups)
    with read_only(source / "pilot.db") as conn:
        found = model_facts(conn, groups)
    main_fields = [HAS, SUSPECTS, *(f"any {g} symptom" for g in CDS_GROUPS), *(f"took {d}" for d in DRUGS), "CDS-symptom effect", "improved", "not improved"]
    flags = {p: {f for f in main_fields if any(answers(f, found[p])) or any(answers(f, coded[p]))} or {"none of these"} for p in sorted(weights)}
    seed = json.loads((source / "design.json").read_text())["seed"] + 4
    rng = random.Random(seed)
    picked = pick(flags, {p: 1 / weights[p] for p in flags}, size, rng)
    lines = [line for line in (source / "items.jsonl").read_text().splitlines() if json.loads(line)["post_id"] in picked]
    rng.shuffle(lines)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "items.jsonl").write_text("".join(line + "\n" for line in lines))
    (folder / "authors.jsonl").write_text("")
    (folder / "design.json").write_text(json.dumps({"from": source.name, "seed": seed}) + "\n")
    (folder / "weights.json").write_text(json.dumps({"weights": {p: 1 / chance for p, chance in picked.items()}, "random": [], "audit": []}) + "\n")
    print(f"{len(lines)} posts to code")


def hand_score(source: Path, folder: Path, codebook: Path) -> None:
    """The extraction, and the pilot's coder, against the person's codes so far. Without a second coding nothing can pass."""
    groups, _ = load_codebook(codebook)
    mine, again = (with_either(coded_facts(folder / "codes.jsonl", kind, groups)) for kind in ("coded", "recoded"))
    if not mine:
        sys.exit("nothing coded yet")
    weights = json.loads((folder / "weights.json").read_text())["weights"]
    with read_only(source / "pilot.db") as conn:
        others = {"extraction": model_facts(conn, groups), "coding": coded_facts(source / "codes.jsonl", "coded", groups)}
    report = {"posts": len(mine), **{who: score_fields({**groups, EITHER: "status"}, mine, with_either(found), weights, [], again) for who, found in others.items()}}
    out = folder / f"by_hand_{len(mine)}_coded_{len(again)}_again.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    share = lambda x: f"{x['value']:.2f} ({x['low']:.2f} to {x['high']:.2f})" if x else "-"  # noqa: E731
    for who in others:
        print(f"\nThe pilot's {who} against {len(mine)} posts coded by hand")
        for f, r in report[who].items():
            print(f"{f:45} {r['result']:32} true {r['true_examples']:>3}  precision {share(r['precision']):21} recall {share(r['recall'])}")
    print(f"\nfull report in {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("corpus")
    c.add_argument("--db", required=True, type=Path)
    c.add_argument("--reading", required=True, type=Path)
    c.add_argument("--out", required=True, type=Path)
    c.add_argument("--after", nargs="*", type=Path, default=[], help="Folders of earlier pilots, whose authors are left out")
    c.add_argument("--pool", type=int, help="Posts to draw that name a drug, and as many that don't (default 1200)")
    for name in ("draw", "check-sample", "score"):
        p = sub.add_parser(name)
        p.add_argument("--dir", required=True, type=Path)
        p.add_argument("--codebook", required=True, type=Path)
        if name == "draw":
            p.add_argument("--posts", type=int, default=FLAGGED, help=f"Flagged posts to code (default {FLAGGED})")
    for name in ("hand-draw", "hand-score"):
        p = sub.add_parser(name)
        p.add_argument("--from", required=True, type=Path, dest="source", help="The pilot whose posts are coded; only read")
        p.add_argument("--dir", required=True, type=Path)
        p.add_argument("--codebook", required=True, type=Path)
        if name == "hand-draw":
            p.add_argument("--posts", type=int, default=BY_HAND, help=f"Posts to code (default {BY_HAND})")
    args = parser.parse_args()
    if args.command == "corpus":
        corpus(args.db, args.reading, args.out, tuple(args.after), args.pool)
    elif args.command == "check-sample":
        check_sample(args.dir, args.codebook)
    elif args.command == "draw":
        draw(args.dir, args.codebook, args.posts)
    elif args.command == "hand-draw":
        hand_draw(args.source, args.dir, args.codebook, args.posts)
    elif args.command == "hand-score":
        hand_score(args.source, args.dir, args.codebook)
    else:
        score(args.dir, args.codebook)


if __name__ == "__main__":
    main()
