"""The independent recalculation, on a made-up database whose answers were worked out by hand."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "studies" / "sct" / "recalculate.py"
HAS, SUSPECTS, HAS_NOT = "says they have CDS", "suspects CDS", "says they do not have CDS"
ATX, LDX, MPH = 1, 2, 3
LABELS = [(HAS, "status"), (SUSPECTS, "status"), (HAS_NOT, "status"), ("Zones out", "daydreaming"),
          ("slow thinking", "mental confusion"), ("tires easily", "low activity"), ("brain fog", "other symptom")]


class Study:
    def __init__(self, path: Path):
        self.db = path / "study.db"
        self.codebook = path / "codebook.toml"
        self.codebook.write_text("\n".join(
            f'[[label]]\nname = "{name}"\ngroup = "{group}"\nmeans = "made up"' for name, group in LABELS))
        self.conn = sqlite3.connect(self.db)
        self.conn.executescript((ROOT / "schema.sql").read_text())
        self.conn.executemany("INSERT INTO extraction_runs VALUES (?, 0, 'x', ?, '{}', 1)", [
            (1, "demographics"), (2, "post_labels"), (3, "treatment_reports"), (4, "report_effects"),
            (5, "post_labels"), (6, "report_effects"), (7, "demographics")])
        self.conn.executemany("INSERT INTO treatment (id, canonical_name) VALUES (?, ?)",
                              [(ATX, "Atomoxetine"), (LDX, "lisdexamfetamine"), (MPH, "methylphenidate")])
        self.n = 0

    def post(self, user, *labels, date=100, body="some words", title=None, parent=None, run=2):
        """A post, and its labels: "x" reports x, "-x" denies it."""
        self.n += 1
        post_id = f"p{self.n:04}"
        self.conn.execute("INSERT OR IGNORE INTO users VALUES (?, 'SCT', 0)", (user,))
        self.conn.execute("INSERT INTO posts (post_id, title, parent_id, user_id, body_text, post_date, scraped_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, 0)", (post_id, title, parent, user, body, date))
        self.conn.execute("INSERT INTO post_runs VALUES (1, ?)", (post_id,))
        self.label(post_id, *labels, run=run)
        return post_id

    def label(self, post_id, *labels, run):
        self.conn.execute("INSERT INTO post_runs VALUES (?, ?)", (run, post_id))
        for label in labels:
            self.conn.execute("INSERT INTO post_labels VALUES (?, ?, ?, ?, 'q')", (
                run, post_id, label.lstrip("-"), "denies" if label.startswith("-") else "reports"))

    def report(self, user, drug, *effects, post_id=None):
        """A treatment report, on its own post unless one is given. An effect is "domain direction[ how]"."""
        post_id = post_id or self.post(user)
        report_id = self.conn.execute(
            "INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength) "
            "VALUES (3, ?, ?, ?, 'positive', 'strong')", (post_id, user, drug)).lastrowid
        self.effects(report_id, *effects, run=4)
        return post_id, report_id

    def effects(self, report_id, *effects, run):
        self.conn.execute("INSERT INTO report_runs VALUES (?, ?)", (run, report_id))
        for i, (domain, direction, *how) in enumerate(effects):
            stopped = how == ["stopped"]
            self.conn.execute(
                "INSERT INTO report_effects (report_id, run_id, ordinal, domain, symptom, direction, attribution, quote, "
                "after_stopping) VALUES (?, ?, ?, ?, 's', ?, ?, 'q', ?)",
                (report_id, run, i, domain, direction, "target" if stopped or not how else how[0], int(stopped)))

    def minor(self, user, value, run=1):
        self.conn.execute("INSERT INTO user_profiles (user_id, run_id, ever_minor) VALUES (?, ?, ?)", (user, run, value))

    def result(self):
        self.conn.commit()
        out = self.db.with_name("out.json")
        subprocess.run([sys.executable, SCRIPT, "--db", self.db, "--codebook", self.codebook, "--out", out], check=True)
        return json.loads(out.read_text())


@pytest.fixture
def study(tmp_path):
    study = Study(tmp_path)
    yield study
    study.conn.close()


def test_who_is_counted(study):
    study.post("have", SUSPECTS, date=1)
    study.post("have", HAS, date=2)
    study.post("suspect", HAS, date=None)          # undated: before every dated one
    study.post("suspect", SUSPECTS, date=1)
    study.post("not", HAS, date=1)
    study.post("not", HAS_NOT, date=2)
    study.post("denies", "-" + HAS)
    study.post("undiagnosed", "-" + HAS, SUSPECTS)  # "I don't have it, but I wonder"
    study.post("turned out not", HAS, HAS_NOT)
    study.post("silent")
    study.post("title only", title="A question", body="[removed]")
    study.post("empty", HAS, body=" [Deleted]\n")
    study.post("empty", HAS, body="", title="[removed]")
    study.post("deleted", HAS)
    study.post("minor", HAS)
    study.minor("minor", 1)
    study.post("corrected", HAS)                    # a newer demographics run no longer says minor
    study.minor("corrected", 1)
    study.minor("corrected", 0, run=7)
    relabelled = study.post("relabelled", HAS)      # a newer labelling run found nothing
    study.label(relabelled, run=5)

    authors = study.result()["authors"]
    # have, corrected / suspect, undiagnosed / silent, title only, relabelled
    assert authors["by_status"] == {HAS: 2, SUSPECTS: 2, "not stated": 3}
    assert authors["eligible"] == 7
    assert authors["excluded_minor"] == 1
    assert authors["excluded_do_not_have_cds"] == 3  # not, denies, turned out not
    assert authors["with_items"] == 11


@pytest.mark.parametrize("effects, outcome", [
    ([("zones out", "improved")], "improved"),
    ([("cds overall", "improved")], "improved"),
    ([("zones out", "improved"), ("slow thinking", "no_change")], "improved"),
    ([("zones out", "improved"), ("side effect", "worsened")], "improved"),
    ([("zones out", "improved"), ("slow thinking", "worsened", "stopped")], "improved"),
    ([("zones out", "improved"), ("slow thinking", "worsened", "other compound")], "improved"),
    ([("zones out", "improved"), ("overall", "no_change")], "improved"),
    ([("zones out", "improved"), ("slow thinking", "worsened")], "mixed"),
    ([("zones out", "improved"), ("zones out", "no_change")], "mixed"),
    ([("zones out", "improved"), ("slow thinking", "mixed")], "mixed"),
    ([("tires easily", "worsened"), ("zones out", "no_change")], "worsened"),
    ([("tires easily", "no_change")], "no change"),
    ([("tires easily", "no_change"), ("zones out", "improved", "stack")], "no change"),
    ([("zones out", "improved", "stack"), ("overall", "improved")], "improved only on a combination"),
    ([("zones out", "worsened", "stopped")], "only got worse after stopping"),
    ([("overall", "improved"), ("brain fog", "improved")], "verdict naming no symptom"),
    ([("brain fog", "improved")], "other effects only"),
    ([("zones out", "improved", "unclear")], "other effects only"),
    ([], "no effect reported"),
])
def test_one_answer_per_author(study, effects, outcome):
    for effect in effects:  # each in its own post: the answer is per author
        study.report("a", ATX, effect)
    if not effects:
        study.report("a", ATX)
    atomoxetine = study.result()["treatments"]["atomoxetine"]
    assert atomoxetine["took_it"] == 1
    assert {k: v for k, v in (atomoxetine["counted"] | atomoxetine["uncounted"]).items() if v} == {outcome: 1}


def test_only_the_latest_report_and_effects_run_of_a_post_count(study):
    post_id, _ = study.report("reclassified", ATX, ("zones out", "improved"))
    study.report("reclassified", ATX, ("zones out", "worsened"), post_id=post_id)
    _, report_id = study.report("reread", ATX, ("zones out", "improved"))
    study.effects(report_id, run=6)
    study.post("not", HAS_NOT)
    study.report("not", ATX, ("zones out", "improved"))
    study.report("empty", ATX, ("zones out", "improved"), post_id=study.post("empty", body="[removed]"))

    atomoxetine = study.result()["treatments"]["atomoxetine"]
    assert atomoxetine["took_it"] == 2
    assert atomoxetine["counted"] == {"improved": 0, "mixed": 0, "worsened": 1, "no change": 0}
    assert atomoxetine["uncounted"]["no effect reported"] == 1


def test_predictions(study):
    good, bad = ("zones out", "improved"), ("zones out", "worsened")
    for i in range(9):
        study.report(f"a{i}", ATX, good)
    study.report("a9", ATX, bad)
    study.report("a0", ATX, ("overall", "no_change"))   # stricter: no longer improved
    study.report("a10", ATX, ("overall", "worsened"))   # stricter: joins, not improved
    study.report("a11", ATX, ("overall", "improved"))   # never counts
    for i in range(6):
        study.report(f"l{i}", LDX, good)
    for i in range(5):                                  # a0-a4 improved on atomoxetine only
        study.report(f"a{i}", MPH, bad)
    study.report("a5", MPH, good)                       # on both
    study.report("a9", MPH, good)                       # on methylphenidate only
    study.report("a6", MPH, ("overall", "no_change"))   # no CDS symptom named, so not on both

    one, two, three = study.result()["predictions"].values()
    # 9 of 10: 2 * (10 + 1) / 1024. 6 of 6: 2 / 64. 5 against 1: 2 * (6 + 1) / 64.
    p1, p2, p3 = 22 / 1024, 2 / 64, 14 / 64
    assert (one["improved"], one["out_of"]) == (9, 10)
    assert (two["improved"], two["out_of"]) == (6, 6)
    assert [one["p"], two["p"], three["p"]] == pytest.approx([p1, p2, p3])
    assert [one["p_holm"], two["p_holm"], three["p_holm"]] == pytest.approx([3 * p1, 3 * p1, p3])
    assert three["reported_on_both"] == 7
    assert (three["improved_on_atomoxetine"], three["improved_on_methylphenidate"]) == (6, 2)
    assert (three["improved_only_on_atomoxetine"], three["improved_only_on_methylphenidate"]) == (5, 1)
    # Stricter: 8 of 11, 2 * (1 + 11 + 55 + 165) / 2048; the others do not change.
    strict1 = 464 / 2048
    assert (one["stricter"]["improved"], one["stricter"]["out_of"]) == (8, 11)
    assert one["stricter"]["p"] == pytest.approx(strict1)
    assert two["stricter"]["p_holm"] == pytest.approx(3 * p2)
    assert one["stricter"]["p_holm"] == pytest.approx(2 * p3)  # Holm never lets a larger p end up smaller
    assert not any(p["supported"] for p in (one, two, three))


def test_a_prediction_the_stricter_repeat_overturns_is_not_supported(study):
    for i in range(12):
        study.report(f"a{i}", ATX, ("zones out", "improved"))
        study.report(f"l{i}", LDX, ("zones out", "improved"))
        study.report(f"b{i}", ATX, ("overall", "no_change"))
    one, two, three = study.result()["predictions"].values()
    assert one["passes"] and not one["stricter"]["passes"] and not one["supported"]
    assert two["passes"] and two["stricter"]["passes"] and two["supported"]
    assert three["p"] == 1 and three["reported_on_both"] == 0


def test_label_counts(study):
    study.post("have", HAS, "Zones out", date=2)
    study.post("have", "Zones out", "-brain fog", date=1)
    study.post("suspect", SUSPECTS, "Zones out", "brain fog")
    study.post("suspect", "-Zones out", date=200)      # a denial does not undo a report
    study.post("silent", "Zones out")
    study.post("not", HAS_NOT, "Zones out")
    labels = study.result()["labels"]
    assert list(labels) == [name for name, group in LABELS if group != "status"]
    assert labels["Zones out"] == {HAS: 1, SUSPECTS: 1, "both": 2}
    assert labels["brain fog"] == {HAS: 0, SUSPECTS: 1, "both": 1}
    assert labels["tires easily"] == {HAS: 0, SUSPECTS: 0, "both": 0}
