"""What rehearsing the r/SCT pilot on made-up posts, and reviewing it, turned up."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import authors  # noqa: E402
import pilot  # noqa: E402
import run_extraction  # noqa: E402
import sct_data  # noqa: E402
from authors import HAS, NOT, NOT_STATED, SUSPECTS, Author, Outcome  # noqa: E402

GROUPS = {HAS: "status", SUSPECTS: "status", NOT: "status", "daydreams": "daydreaming", "zones out": "daydreaming", "loses jobs": "daily impact"}


def facts(*labels, **took):
    return pilot.facts(dict.fromkeys(labels, "reports"), {d: r.replace("_", " ") for d, r in took.items()}, GROUPS)


def scored(eli, model, recoded=None):
    return pilot.score_fields(GROUPS, eli, model, dict.fromkeys(eli, 1.0), [], eli if recoded is None else recoded)


def test_the_right_result_on_the_wrong_drug_is_an_error():
    eli = {f"p{i}": facts(atomoxetine="improved", methylphenidate="worsened") for i in range(40)}
    swapped = {p: facts(atomoxetine="worsened", methylphenidate="improved") for p in eli}
    report = scored(eli, swapped)
    for field in ("improved", "not improved", "worsened"):
        assert (report[field]["precision"]["value"], report[field]["recall"]["value"], report[field]["result"]) == (0, 0, "fails")
    assert report["CDS-symptom effect"]["result"] == "passes"  # both drugs did have an effect
    assert scored(eli, eli)["improved"]["result"] == "passes"
    assert pilot.direction_accuracy(eli, swapped, dict.fromkeys(eli, 1.0)) == {"improved_recall": 0, "not_improved_recall": 0}


def test_each_direction_is_scored():
    results = ["improved", "mixed", "worsened", "no_change"] * 40
    eli = {f"p{i}": facts(atomoxetine=r) for i, r in enumerate(results)}
    model = {p: facts(atomoxetine="no change") if "worsened on atomoxetine" in true else true for p, true in eli.items()}  # misses every harm
    report = scored(eli, model)
    assert {r: report[r]["recall"]["value"] for r in authors.COUNTED} == {"improved": 1, "mixed": 1, "worsened": 0, "no change": 1}
    assert report["no change"]["precision"]["value"] == 0.5 and report["not improved"]["result"] == "passes"


def test_each_symptom_is_scored_and_a_rare_one_is_not_judged():
    eli = {f"p{i}": facts(*(["daydreams"] if i < 40 else []), *(["zones out"] if i < 5 else [])) for i in range(60)}
    report = scored(eli, {p: true - {"zones out"} for p, true in eli.items()})
    assert (report["daydreams"]["result"], report["zones out"]["result"]) == ("passes", "too few examples to judge")
    assert (report["zones out"]["true_examples"], report["zones out"]["recall"]["value"]) == (5, 0)


@pytest.mark.parametrize(("stances", "status"), [
    ({HAS: "reports", SUSPECTS: "reports"}, HAS), ({HAS: "denies"}, NOT), ({SUSPECTS: "reports"}, SUSPECTS), ({SUSPECTS: "denies"}, None), ({}, None)])
def test_a_posts_status_is_worked_out_as_in_the_analysis(stances, status):
    assert pilot.facts(stances, {}, GROUPS) == ({status} if status else set())


def test_new_fields_do_not_change_which_posts_are_drawn():
    true = facts(HAS, "daydreams", "loses jobs", atomoxetine="improved", methylphenidate="no_change")
    assert pilot.sampling_flags(true, GROUPS) == {HAS, "any daydreaming symptom", "loses jobs", "took atomoxetine", "took methylphenidate",
                                                  "CDS-symptom effect", "improved", "not improved"}


def test_the_draw_is_the_same_in_every_process():
    code = ("import sys, random; sys.path[:0] = ['studies/sct', 'src']; import pilot; "
            "flags = {f'p{i}': {'rare', 'common'} if i < 9 else {'common'} for i in range(200)}; "
            "print(list(pilot.pick(flags, dict.fromkeys(flags, 1.0), 30, random.Random(1)).items()))")
    drawn = {subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=os.environ | {"PYTHONHASHSEED": seed}, capture_output=True,
                            text=True, check=True).stdout for seed in ("1", "2")}
    assert len(drawn) == 1


def test_author_audit_agrees_when_both_say_not_cds():
    def coded(n, status, labels=()):
        return {"author": n, "status": status, "labels": list(labels), "took": {}}

    people = {"b": Author("b", "1", labels={"daydreams": "x"}, outcomes={"atomoxetine": Outcome("improved")})}
    found = pilot.author_mismatches([coded(1, NOT, ["daydreams"]), coded(2, NOT_STATED, ["daydreams", "daydreams"]), coded(3, HAS)], people, ["a", "b", "c"])
    assert found == [{"author": 2, "what": "took", "eli": {}, "model": {"atomoxetine": "improved"}},
                     {"author": 3, "what": "status", "eli": HAS, "model": NOT}]


def test_a_post_the_model_never_read_is_not_scored_as_a_no():
    with pytest.raises(SystemExit, match="1 of the coded posts"):
        scored({"p": facts("daydreams"), "q": facts()}, {"p": facts("daydreams")})


def test_authors_drawn_for_the_reading_are_left_out(tmp_path):
    (tmp_path / "items.jsonl").write_text("".join(json.dumps({"post_id": f"p{i}", "user_id": f"u{i}"}) + "\n" for i in range(3)))
    assert pilot.read_authors(tmp_path) == {"u0", "u1", "u2"}


@pytest.fixture
def folder(tmp_path):
    with sqlite3.connect(tmp_path / "pilot.db") as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO users VALUES (?, 'SCT', 0)", [(f"u{i}",) for i in range(200)])
        conn.executemany("INSERT INTO posts (post_id, parent_id, user_id, body_text, post_date, scraped_at) VALUES (?, ?, ?, 'x', 1, 0)",
                         [(f"p{i}", f"p{i - 1}" if i else None, f"u{i}") for i in range(200)])
        conn.execute("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (1, 0, 'x', 'post_labels', '{}')")
        conn.executemany("INSERT INTO post_runs VALUES (1, ?)", [(f"p{i}",) for i in range(200)])
        conn.execute("INSERT INTO post_labels VALUES (1, 'p5', 'daydreams', 'reports', 'x')")
    (tmp_path / "weights.json").write_text(json.dumps({"weights": {f"p{i}": 1 for i in range(0, 200, 2)}, "random": [], "audit": []}))
    (tmp_path / "design.json").write_text('{"seed": 1}')
    return tmp_path


def test_repeat_holds_100_of_the_posts_with_nothing_extracted(folder, monkeypatch):
    monkeypatch.setattr(pilot, "REPEATED", 30)
    pilot.repeat(folder)
    with sct_data.read_only(folder / "repeat.db") as conn:
        kept = {p for (p,) in conn.execute("SELECT post_id FROM posts WHERE user_id != 'deleted'")}
        assert len(kept) == 30 and all(int(p[1:]) % 2 == 0 for p in kept)
        assert conn.execute("SELECT (SELECT COUNT(*) FROM post_runs) + (SELECT COUNT(*) FROM post_labels) + (SELECT COUNT(*) FROM extraction_runs)").fetchone()[0] == 0
        assert not list(conn.execute("PRAGMA foreign_key_check"))
    with sct_data.read_only(folder / "pilot.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM post_labels").fetchone()[0] == 1  # the first run is untouched
    with pytest.raises(SystemExit, match="exists"):
        pilot.repeat(folder)


def test_extraction_ends_by_checking_everything_was_read(folder, monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(run_extraction.subprocess, "run", lambda command, **kw: (ran.append(kw["env"]), type("Done", (), {"returncode": 0}))[1])
    monkeypatch.setattr(run_extraction, "effect_domains", lambda codebook: "overall\n")
    monkeypatch.setattr(sct_data, "require_complete", lambda conn, drugs: sys.exit("3 posts unread"), raising=False)
    arguments = ["x", "--db", str(folder / "pilot.db"), "--codebook", "c.toml", "--work", str(tmp_path / "work")]
    monkeypatch.setattr(sys, "argv", arguments)
    with pytest.raises(SystemExit, match="3 posts unread"):
        run_extraction.main()
    assert len(ran) == 8 and [env["MODEL_FAST"] for env in ran] == [run_extraction.EXTRACTION_MODEL] * 2 + [run_extraction.EXTRACTION_MODEL, run_extraction.EFFECTS_MODEL] * 3
    assert all(env["MODEL_FAST"] == env["MODEL_STRONG"] for env in ran)
    monkeypatch.setattr(sys, "argv", [*arguments, "--only", "labels"])
    run_extraction.main()  # part of a run can't be complete
    assert len(ran) == 9


def test_a_drug_report_whose_effects_were_never_read_is_not_a_no(folder):
    with sqlite3.connect(folder / "pilot.db") as conn:
        conn.execute("INSERT INTO treatment (id, canonical_name) VALUES (1, 'atomoxetine')")
        conn.executemany("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (?, 0, 'x', ?, '{}')",
                         [(2, "treatment_reports"), (3, "report_effects")])
        conn.executemany("INSERT INTO treatment_reports (report_id, run_id, post_id, user_id, drug_id, sentiment, signal_strength) "
                         "VALUES (?, 2, ?, ?, 1, 'positive', 'strong')", [(1, "p5", "u5"), (2, "p6", "u6")])
        conn.execute("INSERT INTO report_runs (run_id, report_id) VALUES (3, 1)")
    with sct_data.read_only(folder / "pilot.db") as conn:
        found = pilot.model_facts(conn, GROUPS)
    assert found["p5"] == {"daydreams", "any daydreaming symptom", "took atomoxetine"}
    assert "p6" not in found and len(found) == 199
