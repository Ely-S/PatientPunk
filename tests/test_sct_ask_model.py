"""The model's reading and coding, with a stubbed model and made-up text."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studies" / "sct"))


@pytest.fixture
def asker(monkeypatch):
    for name in ("LLM_PROVIDER", "CODEX_EFFORT", "LLM_CACHE"):
        monkeypatch.setenv(name, "")  # restored afterwards: importing ask_model sets them
    import ask_model
    return ask_model


def test_reading_logs_themes_and_stops_when_nothing_is_new(asker, tmp_path, monkeypatch):
    (tmp_path / "items.jsonl").write_text("".join(json.dumps({"post_id": f"p{i}", "text": "t", "replying_to": ""}) + "\n" for i in range(300)))
    book = tmp_path / "c.toml"
    book.write_text('[[label]]\nname = "daydreams"\ngroup = "daydreaming"\nmeans = "m"\n')
    calls = []

    def ask(_client, system, prompt, check, again=0):
        assert "add something to them:\ndaydreams." in system
        calls.append(prompt)
        new = [{"name": f"T{len(calls)}", "group": "theme", "means": "The author.", "item": 3}] if len(calls) <= 5 else []
        return check({"items": [{"item": i, "themes": ["T1"], "against": []} for i in range(25)], "new_themes": new})

    monkeypatch.setattr(asker, "ask", ask)
    asker.read(None, tmp_path, book)
    log = asker.Log(tmp_path / "log_sol.jsonl")
    assert len(calls) == 7 and len(log.of("read")) == 175  # 100, one batch with a new theme, two without
    assert list(asker.themes(log)) == ["T1", "T2", "T3", "T4", "T5"] and "- T5: The author." in calls[5]
    group = {"name": "Broad", "group": "theme", "means": "The author.", "not": "x", "example": "e", "from": ["T1", "T2", "T4", "T5"]}
    good = {"themes": [group], "dropped": [{"name": "T3", "reason": "vague"}]}

    def grouped(_client, system, _prompt, check):
        assert "(daydreams)" in system
        for bad in ({"dropped": []}, {"themes": [{**group, "name": "T1"}]}, {"themes": [{**group, "example": ""}]}):
            with pytest.raises(ValueError):
                check({**good, **bad})
        return check(good)

    monkeypatch.setattr(asker, "ask", grouped)
    asker.merge(None, tmp_path, book)
    log = asker.Log(tmp_path / "log_sol.jsonl")
    assert asker.themes(log) == {"Broad": "The author."}
    import codebook_tools
    assert len(codebook_tools.tally(log)[1]["Broad"]["shows"]) == 175 and "TODO" not in codebook_tools.skeleton(log).split("\n", 1)[1]


def test_coding_checks_answers_and_skips_what_is_done(asker, tmp_path, monkeypatch):
    book = tmp_path / "c.toml"
    book.write_text("".join(f'[[label]]\nname = "{n}"\ngroup = "{g}"\nmeans = "m"\n' for n, g in (("says they have CDS", "status"), ("daydreams", "daydreaming"), ("late", "theme"))))
    (tmp_path / "items.jsonl").write_text("".join(json.dumps({"post_id": f"p{i}", "text": "t", "replying_to": ""}) + "\n" for i in range(7)))
    (tmp_path / "authors.jsonl").write_text(json.dumps({"author": 1, "posts": [{"post_id": "p0", "text": "t"}]}) + "\n")
    calls = []

    def ask(_client, system, prompt, check, again=0):
        n = prompt.count("=== ITEM ")
        calls.append((n, again))
        answer = {"status": "says they have CDS", "symptoms": ["daydreams"], "themes": ["late"], "took": {"atomoxetine": "improved"}}
        for wrong in ({"symptoms": ["vibes"]}, {"status": "?"}, {"took": {"aspirin": "improved"}}, {"took": {"atomoxetine": "great"}}):
            with pytest.raises(ValueError):
                check({"items": [{"item": i, **answer, **wrong} for i in range(n)]})
        return check({"items": [{"item": i, **answer} for i in range(n)]})

    monkeypatch.setattr(asker, "ask", ask)
    for what in ("posts", "posts", "again", "authors"):
        asker.code(None, tmp_path, book, what, 2)
    log = asker.Log(tmp_path / "codes.jsonl")
    assert sorted(calls) == sorted([(7, 0), (7, 1), (1, 0)])
    assert [len(log.of(k)) for k in ("coded", "recoded", "author")] == [7, 7, 1]
    assert log.of("coded")[0]["labels"] == ["daydreams", "late", "says they have CDS"] and log.of("author")[0]["status"] == "says they have CDS"


def test_the_drug_check_is_one_call_and_an_unusable_reply_is_not_asked_again(asker, tmp_path, monkeypatch):
    import utilities
    book, calls = tmp_path / "c.toml", []
    book.write_text('[[label]]\nname = "daydreams"\ngroup = "daydreaming"\nmeans = "m"\n')
    (tmp_path / "items.jsonl").write_text("".join(json.dumps({"post_id": f"p{i}", "text": "t", "replying_to": ""}) + "\n" for i in range(60)))
    (tmp_path / "drug_check.json").write_text(json.dumps({"weights": {f"p{i}": 1 for i in range(50)}}))
    replies = ["not JSON", json.dumps({"items": [{"item": i, "took": {"atomoxetine": "improved"}} for i in range(50)]})]

    def llm_call(_client, prompt, model, system, **_):
        calls.append((model, prompt.count("=== ITEM ")))
        return replies.pop(0)

    monkeypatch.setattr(utilities, "llm_call", llm_call)
    with pytest.raises(SystemExit, match="unusable"):
        asker.check_drugs(None, tmp_path, book)
    assert calls == [("gpt-6.2-sol", 50)] and not (tmp_path / "codes.jsonl").exists()
    asker.check_drugs(None, tmp_path, book)
    with pytest.raises(SystemExit, match="already"):
        asker.check_drugs(None, tmp_path, book)
    assert len(calls) == 2 and len(asker.Log(tmp_path / "codes.jsonl").of("checked")) == 50
