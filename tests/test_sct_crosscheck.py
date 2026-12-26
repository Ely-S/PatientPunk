"""The main analysis and the independently written recalculation must agree, on random made-up databases."""
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import analysis  # noqa: E402
import authors  # noqa: E402
import recalculate  # noqa: E402
import sct_data  # noqa: E402

LABELS = {authors.HAS: "status", authors.SUSPECTS: "status", authors.NOT: "status", "Daydreams": "daydreaming",
          "slow thinking": "mental confusion", "tires easily": "low activity", "brain fog": "other symptom", "loses jobs": "daily impact"}
DOMAINS = ("daydreams", "slow thinking", "tires easily", "brain fog", "cds overall", "overall", "side effect", "other effect")


def fill(path: Path, rng: random.Random) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (?, 0, 'x', ?, '{}')",
                         [(1, "treatment_sentiment"), (2, "report_effects"), (3, "post_labels"), (4, "demographics")])
        conn.executemany("INSERT INTO treatment (id, canonical_name) VALUES (?, ?)", list(enumerate(authors.DRUGS, 1)))
        users = [f"u{i}" for i in range(150)] + ["deleted"]
        conn.executemany("INSERT INTO users VALUES (?, 'SCT', 0)", [(u,) for u in users])
        conn.executemany("INSERT INTO user_profiles (user_id, run_id, ever_minor) VALUES (?, 4, ?)", [(u, rng.choice([None, 0, 0, 1])) for u in users[:40]])
        said = ("adhd", "add", "adhd-pi", "audhd", "sct", "adhd/sct", "social anxiety", "gad", "ME/CFS", "burnout", "aphantasia", "autism")
        for n in range(500):
            post, body = f"p{n:03}", rng.choice(["text"] * 9 + ["[removed]"])
            conn.execute("INSERT INTO posts (post_id, user_id, body_text, post_date, scraped_at) VALUES (?, ?, ?, ?, 0)",
                         (post, rng.choice(users), body, 1_500_000_000 + rng.randrange(60) * 5_000_000))
            conn.executemany("INSERT INTO post_runs VALUES (?, ?)", [(3, post)] + [(4, post)] * (rng.random() > 0.02))  # some never read
            conn.executemany("INSERT INTO post_labels VALUES (3, ?, ?, ?, 'q')",
                             [(post, l, rng.choice(["reports"] * 4 + ["denies"])) for l in rng.sample(list(LABELS), rng.choice([0, 0, 1, 2, 3]))])
            if rng.random() < .4:
                conn.execute("INSERT INTO conditions (run_id, user_id, post_id, condition_type, condition_name) SELECT 4, user_id, post_id, ?, ? FROM posts WHERE post_id = ?",
                             (rng.choice(["illness"] * 5 + ["symptom"]), rng.choice(said), post))
            for drug in rng.sample([1, 2, 3], rng.choice([0, 1, 1, 2])):
                for _ in range(rng.choice([1, 1, 2])):  # classified twice: only the newest report counts
                    report = conn.execute("INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength) "
                                          "SELECT 1, post_id, user_id, ?, ?, 'n/a' FROM posts WHERE post_id = ?", (drug, rng.choice(["positive", "positive", "negative", "mixed", "neutral"]), post)).lastrowid
                    conn.execute("INSERT INTO report_runs VALUES (2, ?)", (report,))
                    conn.executemany("INSERT INTO report_effects (report_id, run_id, ordinal, domain, symptom, direction, attribution, quote, after_stopping) "
                                     "VALUES (?, 2, ?, ?, 's', ?, ?, 'q', ?)",
                                     [(report, k, rng.choice(DOMAINS), rng.choice(["improved"] * 3 + ["worsened", "no_change", "mixed"]),
                                       rng.choice(["target"] * 5 + ["stack", "unclear", "other compound"]), int(rng.random() < 0.1)) for k in range(rng.choice([0, 1, 1, 2, 3]))])


@pytest.mark.parametrize("seed", range(12))
def test_both_programs_agree(tmp_path, seed, monkeypatch):
    db, book = tmp_path / "t.db", tmp_path / "c.toml"
    fill(db, random.Random(seed))
    book.write_text("".join(f'[[label]]\nname = "{n}"\ngroup = "{g}"\nmeans = "m"\n' for n, g in LABELS.items()))
    second = recalculate.recalculate(db, book)
    with sct_data.read_only(db) as conn:
        people = list(authors.load_authors(conn, authors.load_codebook(book)[0]).values())
        said = [r for r in conn.execute("SELECT user_id, condition_name FROM conditions_latest WHERE condition_type = 'illness'") if r[0] in {a.user_id for a in people}]
    assert analysis.other_conditions(said) == second["conditions"] and len(second["conditions"]) > 4
    either = [a for a in people if a.status in (authors.HAS, authors.SUSPECTS)]
    assert {d: sum(d in a.outcomes for a in either) for d in authors.DRUGS} == {d: t["took_it_have_or_suspect"] for d, t in second["treatments"].items()}
    assert {l: sum(l in a.denies for a in either) for l, g in LABELS.items() if g != "status"} == second["labels_denied"]
    assert len(people) == second["authors"]["eligible"] > 50
    assert Counter(a.status for a in people) == Counter(second["authors"]["by_status"])
    for drug in authors.DRUGS:
        results = Counter(a.outcomes[drug].result for a in people if drug in a.outcomes)
        theirs = second["treatments"][drug]
        assert sum(results.values()) == theirs["took_it"]
        mine = {k.replace(" ", "_"): results[k] for k in authors.COUNTED}
        assert mine == {k.replace(" ", "_"): v for k, v in theirs["counted"].items()}
        assert sum(a.outcomes[drug].verdict is not None for a in people if drug in a.outcomes) == theirs["whatever_else_they_reported"]["any verdict naming no symptom"]
        assert results["combination only"] == next(v for k, v in theirs["uncounted"].items() if "combin" in k)
        assert results["after stopping only"] == next(v for k, v in theirs["uncounted"].items() if "stopping" in k)
    monkeypatch.setattr(analysis, "MIN_COUNT", 1)  # show every count, to compare them
    for drug in authors.DRUGS:
        theirs, count = second["treatments"][drug]["exploratory"], lambda cell: cell.get("k", 0)
        for group, key in ((people, "verdicts"), (either, "verdicts_have_or_suspect")):
            mine = analysis.sentiment(group, drug)
            assert {v: count(mine[v]) for v in ("positive", "mixed", "negative")} == {v: theirs[key].get(v, 0) for v in ("positive", "mixed", "negative")}
            assert mine["verdict_of_took"]["k"] == sum(theirs[key].values()) > 5
        joint = analysis.treatment(either, drug)["outcomes_of_cds_effect"]
        assert {r: count(joint[r]) for r in authors.COUNTED} == {r: theirs["counted_have_or_suspect"].get(r, 0) for r in authors.COUNTED}
        for symptom, cells in analysis.symptom_table(people, drug, ["daydreams", "slow thinking", "tires easily", "brain fog", "cds overall"]).items():
            found = theirs["symptoms"].get(symptom, {"improved": 0, "worsened": 0, "out_of": 0})
            assert (count(cells.get("improved", {})), count(cells.get("worsened", {})), cells.get("improved", {}).get("n", 0)) == tuple(found.values())
    for label, group in LABELS.items():
        if group != "status":
            for scope, status in (("have", authors.HAS), ("suspect", authors.SUSPECTS)):
                assert sum(label in a.labels for a in people if a.status == status) == second["labels"][label][status], scope
    ours = analysis.predictions(people)
    names = list(second["predictions"])
    for p, name in zip(ours, names):
        other = second["predictions"][name]
        assert p["p_holm"] == round(other["p_holm"], 5) and (p["answer"] == "supported") == other["supported"]
        if "improved" in other:
            assert (p["estimate"]["k"], p["estimate"]["n"]) == (other["improved"], other["out_of"])
            assert (p["stricter_count"]["estimate"]["k"], p["stricter_count"]["estimate"]["n"]) == (other["stricter"]["improved"], other["stricter"]["out_of"])
