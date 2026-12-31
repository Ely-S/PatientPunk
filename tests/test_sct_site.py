"""The website generator, on made-up authors run through the real analysis, so the page and results.json can't drift apart."""
import contextlib
import copy
import json
import random
import re
import sqlite3
import subprocess
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import analysis  # noqa: E402
import build_site  # noqa: E402
from authors import CDS_GROUPS, DRUGS, HAS, NOT, SUSPECTS  # noqa: E402

LABELS = {HAS: "status", SUSPECTS: "status", NOT: "status", "daydreams": "daydreaming", "zones out": "daydreaming", "slow thinking": "mental confusion",
          "tires easily": "low activity", "brain fog": "other symptom", "loses jobs": "daily impact", "time slips away": "theme", "feels <different>": "theme"}
CODEBOOK = "".join(f'[[label]]\nname = "{n}"\ngroup = "{g}"\nmeans = "Invented: the author says so."\n' for n, g in LABELS.items())


def made_up_results(folder: Path) -> dict:
    """About 400 invented authors with random labels and effects, through analysis.analyse."""
    book = folder / "codebook.toml"
    book.write_text(CODEBOOK)
    rng, conn = random.Random(7), sqlite3.connect(folder / "t.db")
    conn.row_factory = sqlite3.Row
    conn.executescript((ROOT / "schema.sql").read_text())
    conn.executemany("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (?, 0, 'x', ?, '{}')",
                     [(1, "treatment_sentiment"), (2, "report_effects"), (3, "post_labels"), (4, "demographics")])
    conn.executemany("INSERT INTO treatment (id, canonical_name) VALUES (?, ?)", list(enumerate(DRUGS, 1)))
    n = 0
    for a in range(400):
        conn.execute("INSERT INTO users VALUES (?, 'SCT', 0)", (f"author{a}",))
        if a < 60:
            conn.execute("INSERT INTO user_profiles (user_id, run_id, age, sex, location, ever_minor) VALUES (?, 4, ?, ?, ?, 0)",
                         (f"author{a}", 20 + a % 40, ("female", "male", "non-binary")[a % 9 // 4], "Canada" if a % 2 else None))
        status = HAS if a < 160 else SUSPECTS if a < 240 else None
        for _ in range(rng.choice((1, 3, 8))):
            n += 1
            conn.execute("INSERT INTO posts (post_id, user_id, body_text, post_date, scraped_at) VALUES (?, ?, 'x', ?, 0)",
                         (f"post{n}", f"author{a}", rng.choice((1_500_000_000, 1_640_000_000, 1_750_000_000))))
            conn.executemany("INSERT INTO post_runs VALUES (?, ?)", [(3, f"post{n}"), (4, f"post{n}")])
            for i, label in enumerate(list(LABELS)[3:]):
                if rng.random() < .3 / (i + 1):
                    conn.execute("INSERT INTO post_labels VALUES (3, ?, ?, ?, 'q')", (f"post{n}", label, "denies" if rng.random() < .1 else "reports"))
            if status:
                conn.execute("INSERT INTO post_labels VALUES (3, ?, ?, 'reports', 'q')", (f"post{n}", status))
            drug = rng.choice((1, 1, 1, 2, 3, None, None))
            if drug:
                rid = conn.execute("INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength) VALUES (1, ?, ?, ?, ?, 'n/a')",
                                   (f"post{n}", f"author{a}", drug, ("positive", "negative", "neutral", "positive", "mixed")[n % 5])).lastrowid
                conn.execute("INSERT INTO report_runs VALUES (2, ?)", (rid,))
                domain = rng.choice(("daydreams", "daydreams", "slow thinking", "cds overall", "overall", "side effect"))
                direction = "worsened" if domain == "side effect" else rng.choices(("improved", "no_change", "worsened", "mixed"), (8, 4, 1 if drug == 1 else 3, 1))[0]
                conn.execute("INSERT INTO report_effects (report_id, run_id, ordinal, domain, symptom, direction, attribution, quote, after_stopping) VALUES (?, 2, 0, ?, 's', ?, 'target', 'q', 0)",
                             (rid, domain, direction))
    conn.commit()
    results = analysis.analyse(conn, book, {"improved_recall": .9, "not_improved_recall": .9})
    assert results["authors"] == 400 and results["who"]["age"] and results["treatments"]["atomoxetine"]["by_symptom"]["daydreams"]  # nothing dropped on the way
    conn.close()
    return json.loads(json.dumps(results))


def made_up_report() -> dict:
    score = {"value": .9, "low": .82, "high": .95, "posts": 60}
    fields = [HAS, SUSPECTS, NOT, "brain fog", "loses jobs", "time slips away", "feels <different>", "any daydreaming symptom", "any mental confusion symptom",
              "any low activity symptom", "daydreams", "zones out", "slow thinking", "tires easily", "mixed", *(f"took {d}" for d in DRUGS), "CDS-symptom effect", "improved", "not improved"]
    return {"fields": {f: {"result": "passes", "true_examples": 50, "precision": score, "recall": score, "self_agreement": .8} for f in fields},
            "coded_by": "gpt-6.1-terra"}


def made_up_group(result: str = "passes") -> dict:
    score = {"value": .9, "low": .82, "high": .95, "posts": 60}
    return {"pilots": [{"pilot": "pilot_3", "result": result, "true_examples": 200, "precision": score, "recall": score, "self_agreement": .91}]}


def made_up_content() -> dict:
    content = tomllib.loads((ROOT / "studies/sct/site/content_example.toml").read_text())
    content.update(approved=True, approved_by="Tester", approved_on="2027-02-01")
    content["site"].update(predictions_url="https://example.org/stamp", personal_stake="Invented stake.", removal_contact="Invented contact.", member_review="Invented review.")
    content["published"]["adults"] = {n: "Held up" for n, g in LABELS.items() if g in CDS_GROUPS}
    content["finding"] += [{"about": d, "title": f"Reports on {d}", "text": "Invented.", "research": "no directly relevant study found", "limits": "Invented.",
                            "search": {"terms": d, "database": "PubMed", "date": "2027-01-01"}} for d in DRUGS]
    return content


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    return made_up_results(tmp_path_factory.mktemp("site"))


def site(results, content=None, report=None, draft=False, group=None):
    return build_site.Site(results, tomllib.loads(CODEBOOK), content or made_up_content(), made_up_report() if report is None else report, draft, group or made_up_group())


class Text(HTMLParser):
    VOID = {"meta", "link", "br"}

    def __init__(self, page):
        super().__init__()
        self.text, self.open, self.attrs = "", [], []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.attrs += [(tag, *a) for a in attrs]
        if tag not in self.VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag

    def handle_data(self, data):
        self.text += data


def test_a_complete_approved_site_builds_and_every_page_follows_the_rules(results, tmp_path):
    s = site(results)
    assert s.problems() == []
    names = build_site.build(s, tmp_path / "out")
    assert names == ["index.html", "symptoms.html", "who.html", "treatments.html", "questions.html", "methods.html"]  # no trajectory labels: no page
    for name in names:
        page = (tmp_path / "out" / name).read_text()
        read = Text(page)
        assert read.open == [], name  # every tag closed
        text = " ".join(read.text.split())
        assert "not medical advice" in text and "No clinician has reviewed" in text and "sleep, mood and thyroid" in text
        assert "How it unfolds" not in text and "DRAFT" not in text and "None" not in text and "To be filled in" not in text
        assert "<script" not in page and not re.search(r"people with (?:cds|sct)", text, re.IGNORECASE)
        assert not [a for a in read.attrs if a[1] == "src" or (a[0] == "link" and "://" in (a[2] or ""))]  # nothing fetched from elsewhere
        assert all(re.search(r"\d+ of [\d,]+ authors? \($", text[:m.start()]) for m in re.finditer(r"[\d.]+%; 95% interval", text)), name  # no share without its count
        assert not re.search(r"\b(?:author|post)\d+\b", text)
        assert "R/SCT" not in text
    who = Text((tmp_path / "out" / "who.html").read_text()).text
    assert who.index("Under 25") < who.index("25 to 34") < who.index("45 or over")
    assert "feels &lt;different&gt;" in (tmp_path / "out" / "index.html").read_text().lower()


def test_a_result_hidden_with_its_neighbour_still_shows_the_two_together(results):
    changed = copy.deepcopy(results)
    changed["treatments"]["atomoxetine"]["by_posting_level"]["1"]["outcomes_of_cds_effect"] = analysis.outcomes(
        analysis.Counter({"improved": 20, "mixed": 4, "worsened": 3, "no change": 13}))
    changed["who"]["stated"]["age"] = {"shown": "hidden"}
    pages = build_site.render(site(changed))
    assert "mixed or worsened: 7 of 40 authors" in pages["treatments.html"]
    assert "Hidden, to protect a group" in pages["who.html"]


def test_treatments_show_both_groups_harm_and_no_change_in_alphabetical_order(results):
    text = Text(build_site.render(site(results))["treatments.html"]).text
    page = build_site.render(site(results))["treatments.html"]
    assert re.findall(r'<h2 id="(\w+)"', page) == sorted(DRUGS)
    for scope in build_site.SCOPES.values():
        assert text.count(scope) >= len(DRUGS)
    assert text.count("Worsened") >= 6 and text.count("No change") >= 6 and "marks 50%" in text and "nothing here ranks them" in text


def test_a_small_share_is_not_rounded_to_nothing():
    assert build_site.words(analysis.share(10, 5598)) == "10 of 5,598 authors (0.2%; 95% interval 0.1% to 0.3%)"
    assert build_site.words(analysis.share(424, 5598)) == "424 of 5,598 authors (8%; 95% interval 7% to 8%)"


def test_a_label_has_one_name_on_every_page(results):
    content = made_up_content()
    content["finding"][0]["title"] = "Holding down a job"  # about "loses jobs"
    pages = build_site.render(site(results, content))
    assert "Holding down a job" in pages["index.html"] and "Holding down a job" in pages["methods.html"]
    named = [m.start() for page in pages.values() for m in re.finditer("loses jobs", page, re.IGNORECASE)]
    explained = sum(page.count("“loses jobs” in our codebook") for page in pages.values())
    assert len(named) == explained == 2  # beside its two definitions, and nowhere else


def test_rare_conditions_are_folded_away(results):
    changed = copy.deepcopy(results)
    changed["who"]["conditions"] = {"ADHD or ADD": analysis.share(1136, 5598), "dyslexia": analysis.share(19, 5598), "other, each under 10": {"shown": "hidden"}}
    page = build_site.render(site(changed))["who.html"]
    in_view = re.sub(r"<details>.*?</details>", "", page, flags=re.S)
    assert "ADHD or ADD" in in_view and "Dyslexia" not in in_view and "Dyslexia" in page and "fewer than 1% of authors" in page


def test_groups_that_disagree_are_flagged(results):
    changed = copy.deepcopy(results)
    cells = [changed["treatments"]["atomoxetine"]["main"][s]["outcomes_of_cds_effect"] for s in build_site.SCOPES]
    cells[0]["improved"], cells[1]["improved"] = analysis.share(60, 100), analysis.share(20, 50)
    assert "These two groups differ" in build_site.render(site(changed))["treatments.html"]
    assert not build_site.differ(analysis.share(60, 100), analysis.share(6, 10))
    assert not build_site.differ(analysis.share(120, 239), analysis.share(69, 151))  # 50% and 46%


def test_every_small_cell_state_is_words():
    cells = [analysis.share(1, 5), analysis.share(6, 12), analysis.share(20, 40), analysis.harm(3, 50), analysis.harm(0, 50), {"shown": "hidden"}, {"shown": "hidden: it would give away a smaller group's count"},
             *analysis.outcomes(analysis.Counter({"improved": 20, "mixed": 4, "worsened": 3, "no change": 13})).values()]
    phrases = [build_site.words(c) for c in cells]
    assert phrases[:4] == ["too few reports to show (fewer than 10 authors)", "6 of 12 authors, too few for a percentage",
                           "20 of 40 authors (50%; 95% interval 35% to 65%)", "reported, by fewer than 10 authors"]
    with pytest.raises(ValueError, match="unknown cell"):
        build_site.words({"shown": "new state"})


@pytest.mark.parametrize(("change", "problem"), [
    (lambda c, r: c.update(approved=False), "isn't approved"),
    (lambda c, r: c["site"].update(removal_contact=""), "removal_contact is empty"),
    (lambda c, r: c["site"].update(personal_stake=" "), "personal_stake is empty"),
    (lambda c, r: r["fields"]["loses jobs"].update(result="fails"), "'loses jobs' would be shown with a count but the pilot says: fails"),
    (lambda c, r: r["fields"].pop("zones out"), "without_counts: zones out"),
    (lambda c, r: r["fields"]["improved"].update(result="coded once so far"), "coded once so far"),
    (lambda c, r: c["published"]["adults"].pop("zones out"), "says nothing about 'zones out'"),
    (lambda c, r: c["published"].update(citations=[]), "[published] citations is empty"),
    (lambda c, r: c["finding"][0].update(research="proves it"), "research must be one of"),
    (lambda c, r: c["finding"][0].update(citations=[]), "at least one citation"),
    (lambda c, r: c["finding"][1].update(search={}), "give the search used"),
    (lambda c, r: c["finding"][0]["paraphrases"][0].pop("checked"), "no checked date"),
    (lambda c, r: c["finding"].pop(), "has no finding"),
    (lambda c, r: c["finding"][0].update(text="see https://www.reddit.com/r/x"), "a Reddit link"),
    (lambda c, r: c["finding"][0].update(text="People with CDS lose jobs"), "say \"r/SCT authors\""),
    (lambda c, r: c["finding"][0]["citations"][0].update(url="javascript:alert(1)"), "not an https link"),
    (lambda c, r: c["coding"].update(coded_by="someone else"), "but the pilot's report says 'gpt-6.1-terra'"),
    (lambda c, r: c["coding"].update(coder_kind=""), "coder_kind must be one of"),
    (lambda c, r: c["coding"].update(coder_kind="model and person"), "checked_by_hand is empty"),
])
def test_what_stops_a_build(results, change, problem):
    content, report = made_up_content(), made_up_report()
    change(content, report)
    found = site(results, content, report).problems()
    assert len(found) == 1 and problem in found[0], found


def test_what_did_not_pass_can_be_described_without_a_number(results):
    content, report = made_up_content(), made_up_report()
    for field in ("loses jobs", "took methylphenidate"):
        report["fields"][field]["result"] = "fails"
    content["without_counts"] = ["loses jobs", "methylphenidate"]
    s = site(results, content, report)
    assert s.problems() == []
    pages = build_site.render(s)
    card = next(a for a in pages["index.html"].split("<article")[1:] if "Work is where it shows first" in a)
    assert "No number: the labels for this failed" in card and " authors (" not in card
    section = pages["treatments.html"].split('id="methylphenidate"')[1].split("Three predictions")[0]
    assert "described without numbers" in section and "%" not in section and "Took it" not in section
    listed, answered = pages["treatments.html"].split("Not judged")[1].split("</ul>", 1)
    assert "more report improvement on atomoxetine than on methylphenidate" in listed and "more report improvement on atomoxetine than on methylphenidate" not in answered


@pytest.mark.parametrize(("coding", "says", "never"), [
    ({}, ["gpt-6-luna, an AI model", "read by gpt-6.1-terra, the same model that checked the labels", "checked against another AI model, not against a person", "gpt-6.1-terra, from the same company", "No person coded the posts",
          "If both models make the same mistake", "compares that model with itself"], ["a person, coded"]),
    ({"coder_kind": "model and person", "checked_by_hand": "Eli recoded 60 posts."}, ["A person checked part of it. Eli recoded 60 posts.", "another AI model"], ["No person coded"]),
    ({"coder_kind": "person", "coded_by": "Eli"}, ["Eli, a person, coded", "not that someone else would agree"], ["another AI model", "same company"]),
])
def test_methods_say_who_really_coded(results, coding, says, never):
    content, report = made_up_content(), made_up_report()
    content["coding"].update(coding)
    report["coded_by"] = content["coding"]["coded_by"]
    text = " ".join(Text(build_site.render(site(results, content, report))["methods.html"]).text.split())
    assert all(s in text for s in says) and not any(s in text for s in never)


def test_methods_give_the_drug_check_with_its_ranges(results):
    share = {"value": .84, "low": .7, "high": .92, "posts": 55}
    report = made_up_report() | {"drug_check": {"by": "gpt-6.2-sol", "posts": 50, "extraction": {"same result": share}, "coding": {"same result": None}}}
    text = " ".join(Text(build_site.render(site(results, made_up_content(), report))["methods.html"]).text.split())
    assert "gpt-6.2-sol, a third model" in text and "coded 50 posts" in text and "84% (70% to 92%)" in text and "checking model for not measured" in text


def test_the_command_refuses_then_drafts_and_removes_stale_pages(results, tmp_path):
    (tmp_path / "results.json").write_text(json.dumps(results))
    (tmp_path / "codebook.toml").write_text(CODEBOOK)
    out = tmp_path / "out"
    command = [sys.executable, str(ROOT / "studies/sct/build_site.py"), "--results", str(tmp_path / "results.json"), "--codebook", str(tmp_path / "codebook.toml"),
               "--content", str(ROOT / "studies/sct/site/content_example.toml"), "--out", str(out)]
    refused = subprocess.run(command, capture_output=True, text=True)
    assert refused.returncode and "Not built" in refused.stderr and not out.exists()
    out.mkdir()
    (out / "how-it-unfolds.html").write_text("old")
    assert subprocess.run([*command, "--draft"], capture_output=True, text=True).returncode == 0
    pages = {p.name: p.read_text() for p in out.glob("*.html")}
    assert "how-it-unfolds.html" not in pages and all("DRAFT: not approved" in p for p in pages.values())
    assert "not validated" in pages["index.html"] and "To be filled in by Eli" in pages["methods.html"]


def test_predictions_that_cannot_be_judged_are_listed_without_an_answer(results):
    content = made_up_content() | {"without_counts": list(DRUGS)}
    section = Text(build_site.render(site(results, content))["treatments.html"]).text.split("Three predictions made in advance")[1]
    assert all(p["prediction"] in section for p in results["predictions"]) and "Not judged" in section
    assert "p =" not in section and "Inconclusive" not in section


def test_a_drug_shows_how_many_took_it_even_when_its_results_cannot_be_shown(results):
    page = build_site.render(site(results, made_up_content() | {"without_counts": list(DRUGS)}))["treatments.html"]
    for drug in DRUGS:
        section = re.sub(r"<[^>]+>", " ", page.split(f'id="{drug}"')[1].split("<h2")[0])
        took = results["treatments"][drug]["main"][build_site.ALL]["took"]
        assert f'{took["k"]} of {took["n"]} authors' in section and "described without numbers" in section
        assert not re.search("Improved|Worsened|Reported a side effect", section)
    assert "marks 50%" not in page


def explored(results):
    return build_site.render(site(results, made_up_content() | {"without_counts": list(DRUGS), "medicines_exploratory": True}))


def test_exploratory_results_are_shown_and_marked_only_when_asked_for(results):
    pages = explored(results)
    page = pages["treatments.html"]
    assert page.count('id="exploratory"') == 1 and page.count("Exploratory results <span class=\"tag\">not validated</span>") == len(DRUGS)
    text = " ".join(Text(page).text.split())
    assert "not reliable enough to act on" in text and "described without numbers" not in text and "can’t settle them either" in text
    assert "We decided this after seeing the results" in pages["methods.html"]
    said = results["treatments"]["atomoxetine"]["sentiment"][build_site.ALL]["positive"]
    assert f'{said["k"]} of {said["n"]} authors' in text and "Improved, without low-activity symptoms" in text and "Got worse" in text
    plain = build_site.render(site(results, made_up_content() | {"without_counts": list(DRUGS)}))
    assert "Exploratory" not in plain["treatments.html"] and "exploratory results" not in plain["methods.html"]


def test_exploratory_results_say_who_drops_out_and_that_a_verdict_can_include_combinations(results):
    treatments = results["treatments"]["atomoxetine"]
    before = treatments["main"][build_site.ALL]["outcomes_of_cds_effect"]["improved"]["n"]
    after = treatments["repeated_with"]["without low activity"]["outcomes_of_cds_effect"]["improved"]["n"]
    pages = explored(results)
    text = " ".join(Text(pages["treatments.html"]).text.split())
    assert (f"This leaves {after:,} of the {before:,} authors" in text) == (10 <= after < before)
    assert "a combination that includes this medicine" in text
    assert "combinations with other medicines" in " ".join(Text(pages["methods.html"]).text.split())


def test_a_full_reading_that_scored_differently_is_disclosed(results):
    plain = build_site.render(site(results))
    assert not any("rerun" in page for page in plain.values())
    content = made_up_content()
    content["site"]["rerun"] = "Invented: one label fell to 0.79."
    pages = build_site.render(site(results, content))
    assert 'href="methods.html#rerun"' in pages["index.html"]
    assert pages["methods.html"].count('id="rerun"') == 1 and "one label fell to 0.79" in pages["methods.html"]


def test_exploratory_results_never_give_a_count_under_10(results):
    for section in explored(results)["treatments.html"].split("Exploratory results <span")[1:]:
        assert not re.search(r"\b[1-9] of [\d,]+ authors", section.split("</article>")[0].split("Three predictions")[0])
    cell = lambda k, n: {"shown": "percent", "k": k, "n": n, "share": k / n, "low": 0, "high": 1}  # noqa: E731
    names, s = {"a": "First", "b": "Second", "c": "Third"}, site(results)
    whole = {"a": cell(40, 80), "b": cell(33, 80), "c": cell(7, 80)}
    text = build_site.exploratory_shares(s, names, whole, {"a": cell(20, 40)})
    assert "First" in text and "Second" not in text and "Third" not in text  # the third could be worked out from the others
    assert "20 of 40" in text and "35 of 60" not in build_site.exploratory_shares(s, names, whole, {"a": cell(35, 60)})  # 5 of the other 20
    assert "fewer than 10" in build_site.exploratory_shares(s, names, whole | {"a": cell(4, 80)}, {"a": cell(4, 40)})


def test_a_label_that_just_missed_is_marked_and_one_that_missed_by_more_is_not_shown(results):
    report = made_up_report()
    miss = lambda field, p, r: report["fields"][field].update(result="fails", precision={"value": p, "low": .7, "high": .9, "posts": 60}, recall={"value": r, "low": .7, "high": .9, "posts": 60})  # noqa: E731
    miss("slow thinking", .77, .87)
    miss("tires easily", .81, .776)
    miss("zones out", .769, .9)
    miss("brain fog", .79, .79)
    miss(HAS, .84, .78)
    s = site(results, report=report)
    assert [f for f in report["fields"] if s.near(f)] == ["slow thinking", "tires easily"]
    assert [p.split("'")[1] for p in s.problems()] == ["brain fog", "zones out"] or [p.split("'")[1] for p in s.problems()] == ["zones out", "brain fog"]
    pages = build_site.render(site(results, made_up_content() | {"without_counts": ["zones out", "brain fog"]}, report))
    assert "just missed our accuracy mark: precision 0.770, recall 0.870" in pages["symptoms.html"] and "just missed our accuracy mark" in pages["index.html"]
    report["fields"]["slow thinking"]["self_agreement"] = .5
    assert not s.near("slow thinking")


def test_labels_are_shown_for_one_group_that_has_to_pass(results):
    pages = build_site.render(site(results))
    assert "say they have or suspect CDS" in pages["index.html"] and "authors who suspect CDS" not in "".join(pages.values())
    assert "worked out after the results" in pages["methods.html"] and "Changed after we saw the results" in pages["methods.html"]
    failed = site(results, group=made_up_group("fails"))
    assert len(failed.problems()) == 1 and "would be shown with counts but its accuracy says: fails" in failed.problems()[0]
    assert "not validated" in build_site.render(failed)["who.html"]


def test_who_says_they_do_not_have_it_never_blocks_and_is_explained(results):
    report = made_up_report()
    report["fields"][NOT]["result"] = report["fields"][HAS]["result"] = "not validated: too few examples"
    s = site(results, report=report)
    assert s.problems() == [] and "used only for this" in build_site.render(s)["who.html"] and "used only to leave authors out" in build_site.render(s)["methods.html"]


def test_few_denials_are_named_without_a_count(results):
    changed = copy.deepcopy(results)
    cells = changed["labels"][build_site.EITHER]
    cells["brain fog"]["denies"], cells["daydreams"]["denies"], cells["loses jobs"]["denies"] = analysis.harm(3, 240), analysis.harm(12, 240), analysis.harm(0, 240)
    pages = build_site.render(site(changed))
    assert "not true of them: fewer than 10 authors" in pages["symptoms.html"] and " 3 of 240" not in pages["symptoms.html"]
    assert "not true of them: 12 of 240 authors" in pages["symptoms.html"]
    card = next(a for a in pages["index.html"].split("<article")[1:] if "Work is where it shows first" in a)
    assert "not true of them" not in card.split("</article>")[0]


def test_safety_notes_and_paraphrases_are_never_folded_away(results):
    content = made_up_content()
    content["finding"][0]["safety"] = {"text": "Invented danger.", "url": "https://example.org/safe"}
    page = build_site.render(site(results, content))["index.html"]
    in_view = re.sub(r"<details>.*?</details>", "", page, flags=re.S)
    assert "Invented danger." in in_view and "lost two jobs in a year" in in_view
    assert "Invented: one study found the same." in page and "Invented: one study found the same." not in in_view


def test_spellings_of_one_condition_count_each_author_once():
    rows = [("a", "adhd"), ("a", "add"), ("a", "ADHD, inattentive type"), ("b", "adhd-pi"), ("c", "audhd"), ("d", "sct"), ("d", "cds (sct)"), ("e", "adhd/sct"),
            ("f", "burnout"), ("g", "social anxiety"), ("h", "generalized anxiety disorder"), ("i", "aphantasia"), ("j", "major depressive disorder"), ("j", "addiction")]
    assert analysis.other_conditions(rows) == {"ADHD or ADD": 4, "autism": 1, "social anxiety": 1, "anxiety, other than social": 1, "aphantasia": 1, "depression": 1, "addiction": 1}


def test_the_joint_group_is_scored_as_one_status(tmp_path, monkeypatch):
    """Mixing up "has" and "suspects" is no mistake for the joint group; missing both is."""
    import group_accuracy
    (tmp_path / "weights.json").write_text(json.dumps({"weights": {str(i): 1.0 for i in range(80)}, "random": []}))
    (tmp_path / "book.toml").write_text(CODEBOOK)
    coded = {str(i): {HAS} if i < 40 else set() for i in range(80)}
    model = {str(i): {SUSPECTS} if i < 36 else {NOT} if i < 76 else {HAS} for i in range(80)}
    monkeypatch.setattr(group_accuracy, "read_only", lambda path: contextlib.nullcontext())
    monkeypatch.setattr(group_accuracy.pilot, "model_facts", lambda conn, groups: model)
    monkeypatch.setattr(group_accuracy.pilot, "coded_facts", lambda path, kind, groups: coded)
    score = group_accuracy.score(tmp_path, tmp_path / "book.toml")
    assert (score["result"], score["true_examples"], score["precision"]["value"], score["recall"]["value"]) == ("passes", 40, .9, .9)


def test_full_reading_marks_and_topic_navigation(results):
    content = made_up_content()
    content["full_reading"] = {"daydreams": .785, "slow thinking": "passed"}
    content["topics"] = {"Time & work": ["loses jobs"]}
    pages = build_site.render(site(results, content))
    for name in ("index.html", "symptoms.html"):
        assert "Full reading 0.785 · below 0.80" in pages[name]
        assert "Full reading ≥ 0.80" in pages[name]
    assert 'href="#topic-1">Time &amp; work' in pages["index.html"]
    assert 'id="topic-1"' in pages["index.html"] and "Other experiences" in pages["index.html"]


def test_private_story_is_never_in_public_output(results, tmp_path):
    content = made_up_content()
    content["site"]["personal_story"] = True
    (tmp_path / "story.html").write_text("old private copy")
    build_site.build(site(results, content), tmp_path)
    assert not (tmp_path / "story.html").exists()
    assert "story.html" not in (tmp_path / "index.html").read_text()
