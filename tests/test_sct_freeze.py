"""The r/SCT study's codebook tools and freeze, on made-up notes, posts and codebooks only."""
import json
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import codebook_tools as tools  # noqa: E402
import freeze  # noqa: E402
from authors import CDS_GROUPS, HAS, NOT, SUSPECTS, effect_domains  # noqa: E402
from local_page import Log  # noqa: E402


def entry(kind, name, group=None, **extra):
    fields = {"name": name, **({"group": group} if group else {}), "means": "m", **({"example": "Purple."} if group else {}), **extra}
    return f"[[{kind}]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in fields.items() if v is not None)


def book(*more, effects=tools.EFFECTS):
    labels = [entry("label", s, "status") for s in (HAS, SUSPECTS, NOT)] + [entry("label", f"a {g}", g) for g in CDS_GROUPS]
    return "\n".join([*labels, *more, *(entry("effect", e) for e in effects)])


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "corpus.db"
    with sqlite3.connect(path) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.execute("INSERT INTO users VALUES ('u', 'SCT', 0)")
        conn.execute("INSERT INTO posts (post_id, user_id, title, body_text, scraped_at) VALUES ('p', 'u', 'Made up', "
                     "'Well, I don’t remember where MY green umbrella went.', 0)")
    return path


@pytest.fixture
def codebook(tmp_path):
    path = tmp_path / "codebook.toml"
    path.write_text(book())
    return path


@pytest.fixture
def reading(tmp_path):
    folder = tmp_path / "reading"
    folder.mkdir()
    (folder / "items.jsonl").write_text("".join(json.dumps({"post_id": f"p{n}", "user_id": "u", "level": "1" if n < 2 else "20+", "period": "2012-2020",
                                                            "text": "made up", "replying_to": ""}) + "\n" for n in range(5)))
    log = Log(folder / "log_sol.jsonl")

    def read(post, *themes, against=(), note=""):
        log.add("read", post_id=post, themes=list(themes), against=list(against), note=note, by="a model")

    log.add("theme_added", name="Fog", means='a "cloud"', post_id="p0", group="theme", by="a model")
    log.add("theme_added", name="Late", means="", post_id="p0")
    read("p0", "Fog", "Late", note="see again")
    read("p1", "Fog", against=["Late"])
    log.add("theme_changed", name="Fog", into=["Haze"], reason="clearer")
    log.add("theme_changed", name="Late", into=["Always late", "Loses time"], reason="two things")
    read("p2", "Haze", "Always late")
    read("p3", "Haze")
    log.add("reopened", post_id="p3")
    log.add("theme_added", name="Dropped", means="", post_id="p2")
    log.add("theme_changed", name="Dropped", into=[], reason="nothing there")
    return folder


def test_notes_follow_renames_splits_and_drops(reading):
    read, found = tools.tally(Log(reading / "log_sol.jsonl"))
    assert read == 3  # p3 was reopened and not read again
    assert found == {"Haze": {"shows": ["p0", "p1", "p2"], "against": [], "split": []},
                     "Always late": {"shows": ["p2"], "against": [], "split": ["p0", "p1"]},
                     "Loses time": {"shows": [], "against": [], "split": ["p0", "p1"]}}


def test_notes_are_written_not_printed(reading, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["x", "notes", "--reading", str(reading)])
    tools.main()
    assert capsys.readouterr().out.startswith("3 items read, 3 themes, from log_sol.jsonl.")
    text = (reading / "themes.md").read_text()
    assert "3 items read by a model, 3 themes." in text
    assert "Shown by 3, against it 0" in text and "By posting level: 1: 2, 2-4: 0, 5-19: 0, 20+: 1" in text
    assert '"Late" became "Always late" and "Loses time". Why: two things' in text and '"Dropped" was dropped. Why: nothing there' in text
    assert "p0: see again" in text
    labels = tomllib.loads((reading / "codebook_themes.toml").read_text())["label"]
    assert [l["name"] for l in labels] == ["Haze", "Always late", "Loses time"]
    assert (labels[0]["means"], labels[0]["group"]) == ('a "cloud"', "theme")
    assert labels[1]["means"] == "TODO" and "TODO" in labels[1]["group"]
    with pytest.raises(SystemExit, match="may have been edited"):
        tools.write_notes(reading)


def test_a_persons_log_comes_first_and_any_log_can_be_named(reading, tmp_path):
    Log(reading / "log.jsonl").add("theme_added", name="Mine", means="")
    assert tools.write_notes(reading, reading / "log_sol.jsonl")[1:] == (3, reading / "log_sol.jsonl")
    (reading / "codebook_themes.toml").unlink()
    assert tools.write_notes(reading) == (0, 1, reading / "log.jsonl")
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit, match="nothing has been read"):
        tools.write_notes(tmp_path / "empty")


def test_a_finished_codebook_passes_and_a_skeleton_does_not(codebook, db, reading):
    assert tools.problems(codebook, db) == []
    codebook.write_text(book() + "\n" + tools.skeleton(Log(reading / "log_sol.jsonl")))
    found = tools.problems(codebook, db)
    assert 'label "Haze": "example" still says TODO' in found and 'label "Always late": "means" still says TODO' in found


@pytest.mark.parametrize(("text", "problem"), [
    ("[[label", "not valid TOML"),
    (book(entry("label", "x", "theme", example=None)), 'label "x" has no example'),
    (book(entry("label", "", "theme")), "label number 7 has no name"),
    (book(entry("label", "Overall", "other symptom")), 'the name "overall" is used 2 times'),
    (book(entry("label", "a|b", "theme")), "can't contain |"),
    (book().replace(HAS, "has it"), f'the status label "{HAS}" is missing'),
    (book().replace('"low activity"', '"tired"'), 'no label is in the group "low activity"'),
    (book(effects=tools.EFFECTS[1:]), 'the [[effect]] "cds overall" is missing'),
])
def test_check_names_each_problem(codebook, db, text, problem):
    codebook.write_text(text)
    assert any(problem in p for p in tools.problems(codebook, db)), tools.problems(codebook, db)


def test_an_example_from_a_post_is_caught_without_showing_the_post(codebook, db):
    codebook.write_text(book(entry("label", "copied", "theme", example="I dont remember where, my GREEN one is"),
                             entry("label", "four words only", "theme", example="Remember where my green hat is")))
    found = tools.problems(codebook, db)
    assert len(found) == 1 and found[0].startswith('label "copied"') and "umbrella" not in found[0] and "remember" not in found[0]


@pytest.fixture
def git(monkeypatch):
    """A clean checkout and a known Codex; ``status`` is what git reports as uncommitted."""
    state = {"status": "", "rev-parse": "c" * 40, "--version": "codex 1"}
    monkeypatch.setattr(freeze, "_run", lambda *command: state[command[1]])
    monkeypatch.delenv("ASK_EFFORT", raising=False)
    return state


def test_freeze_then_verify_lists_only_what_changed(codebook, db, tmp_path, git, monkeypatch):
    out = tmp_path / "freeze.json"
    manifest = freeze.write(codebook, db, out)
    what = manifest["frozen"]
    used = what["settings"]
    assert (used["extraction_model"], used["extraction_effort"], used["extraction_batch_size"]) == ("gpt-6-luna", "medium", 20)
    assert (used["label_effort"], used["label_batch_size"], used["label_passes"], used["effects_model"], used["effects_effort"], used["effects_batch_size"]) == ("high", 10, 2, "gpt-6.1-terra", "medium", 10)
    assert used["coding_model"] == "gpt-6.1-terra" and used["coding_effort"] and used["codex"] == "codex 1"
    assert {"uv.lock", "schema.sql", "drug_files/dexmethylphenidate.txt", "studies/sct/ask_model.py", "src/pipeline/labels.py"} <= what["files"].keys()
    assert len(what["prompts"]) == 10 and len(manifest["combined_sha256"]) == 64
    assert freeze.verify(codebook, out) == []
    with pytest.raises(SystemExit, match="never overwritten"):
        freeze.write(codebook, db, out)

    git["--version"] = "codex 2"
    monkeypatch.setenv("ASK_EFFORT", "low")
    codebook.write_text(book().replace('means = "m"', 'means = "n"', 1))
    assert freeze.verify(codebook, out) == ["codebook: sha256 changed", "prompts: labels changed", "settings: codex changed from codex 1 to codex 2",
                                            f"settings: coding_effort changed from {used['coding_effort']} to low"]
    edited = json.loads(out.read_text())
    edited["frozen"]["settings"]["extraction_batch_size"] = 5
    out.write_text(json.dumps(edited))
    assert "manifest itself was edited" in freeze.verify(codebook, out)[0]


def test_freeze_refuses_a_dirty_checkout_or_an_unfinished_codebook(codebook, db, tmp_path, git):
    git["status"] = " M schema.sql"
    with pytest.raises(SystemExit, match="uncommitted"):
        freeze.write(codebook, db, tmp_path / "f.json")
    git["status"] = ""
    codebook.write_text(book(entry("label", "x", "theme", example="TODO")))
    with pytest.raises(SystemExit, match="isn't ready"):
        freeze.write(codebook, db, tmp_path / "f.json")
    assert not (tmp_path / "f.json").exists()


def test_frozen_prompts_are_the_ones_the_pipeline_sends(codebook, tmp_path, monkeypatch):
    """Run the treatment and effects steps with the model stubbed, and compare the system prompts they send."""
    import run_effects_pipeline
    import run_sentiment_pipeline
    from pipeline import classify, report_context

    path, sent = tmp_path / "t.db", set()
    with sqlite3.connect(path) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.execute("INSERT INTO users VALUES ('u', 'SCT', 0)")
        conn.execute("INSERT INTO posts (post_id, user_id, title, body_text, scraped_at) VALUES ('p', 'u', 'Made up', 'Ritalin helped me.', 0)")

    def call(_client, prompt, *, system=None, **_):
        sent.add(system)
        if system is None:
            return '["yes"]'
        if '"items"' in prompt:
            return '[{"item_id": 0, "effects": []}]'
        return '[{"sentiment": "positive", "signal": "moderate", "personal_use": true, "side_effects": []}]'

    for module in (classify, report_context):
        monkeypatch.setattr(module, "llm_call", call)
    for module in (run_sentiment_pipeline, run_effects_pipeline):
        monkeypatch.setattr(module, "get_client", lambda: None)
    (tmp_path / "domains.txt").write_text(effect_domains(codebook))
    drugs = ROOT / "drug_files"
    monkeypatch.setattr(sys, "argv", ["x", "--db", str(path), "--output-dir", str(tmp_path / "o"), "--drug-file", str(drugs / "methylphenidate.txt"),
                                      "--drug-exclude-file", str(drugs / "dexmethylphenidate.txt")])
    run_sentiment_pipeline.main()
    monkeypatch.setattr(sys, "argv", ["x", "--db", str(path), "--drug", "methylphenidate", "--domains-file", str(tmp_path / "domains.txt")])
    run_effects_pipeline.main()
    frozen = freeze.prompts(codebook)
    assert sent - {None} == {frozen["methylphenidate reports"], frozen["methylphenidate effects"]}


def test_git_state_is_read_from_this_checkout():
    assert freeze._run("git", "rev-parse", "HEAD") == subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
