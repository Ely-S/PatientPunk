"""The r/SCT study's scripts, on made-up items only."""
import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import draw_reading  # noqa: E402
import local_page  # noqa: E402
import reading_page  # noqa: E402
import sct_data  # noqa: E402


@pytest.mark.parametrize(("text", "minor"), [
    ("I'm 16 and this is me", True), ("im 15.", True), ("As a 17 year old", True), ("Me (16F) again", True), ("[M15] hello", True),
    ("I am only 14", True), ("When I was 15 it began", False), ("since 16 years old", False), ("I'm 17 mg into it", False),
    ("I'm 26", False), ("I'm 160 cm", False), ("My son (15M)", True), ("I'm 12 weeks in", False), ("I'm 10 years into this", False),
])
def test_stated_minor_reads_only_a_present_age(text, minor):
    assert bool(sct_data.STATED_MINOR.search(text)) == minor


def items(authors=400, per_author=2):
    levels, periods = sct_data.LEVELS, sct_data.PERIODS
    return [{"post_id": f"p{a}_{n}", "user_id": f"u{a}", "level": levels[a % 4], "period": periods[(a // 4) % 3],
             "text": ("I'm 16. " if a == 0 else "") + "x" * 600} for a in range(authors) for n in range(per_author)]


def test_draw_is_balanced_repeatable_and_one_per_author():
    chosen, minors = draw_reading.draw(items(), seed=1, min_chars=500, batches=2)
    again, _ = draw_reading.draw(items(), seed=1, min_chars=500, batches=2)
    assert chosen == again and len(chosen) == 150 and minors == 1
    assert len({i["user_id"] for i in chosen}) == 150 and "u0" not in {i["user_id"] for i in chosen}
    cells = [sum((i["level"], i["period"]) == c for i in chosen[:100]) for c in {(i["level"], i["period"]) for i in chosen}]
    assert len(cells) == 12 and min(cells) >= 8 and max(cells) <= 9


def test_usable_items_leaves_out_deleted_and_empty(tmp_path):
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO users VALUES (?, 't', 0)", [("a",), ("deleted",)])
        conn.executemany("INSERT INTO posts (post_id, parent_id, user_id, title, body_text, post_date, scraped_at) VALUES (?,?,?,?,?,?,0)", [
            ("1", None, "a", "Title", "Body", 1_600_000_000), ("2", "1", "a", None, "[removed]", 1_700_000_000),
            ("3", "1", "deleted", None, "hi", 1_700_000_000), ("4", "1", "a", None, "hello", 1_710_000_000)])
    with sct_data.read_only(db) as conn:
        assert [(i["post_id"], i["text"], i["level"], i["period"]) for i in sct_data.usable_items(conn)] == [
            ("1", "Title\n\nBody", "2-4", "2012-2020"), ("4", "hello", "2-4", "2024-2026")]


@pytest.fixture
def page(tmp_path):
    log = local_page.Log(tmp_path / "log.jsonl")
    made_up = [{"post_id": f"p{n}", "text": f"made-up <b>{n}</b>", "replying_to": ""} for n in range(200)]
    return reading_page.make_app(made_up, log), log, [i["post_id"] for i in made_up]


def test_reading_starts_with_expectations_then_logs_themes(page, tmp_path):
    app, log, _ = page
    assert "Before you read" in app("/", {})[1] and "made-up" not in app("/", {})[1]
    app("/", {"expectations": ["Fog"]})
    assert "made-up &lt;b&gt;0" in app("/", {})[1]  # text is escaped
    app("/", {"post_id": ["p0"], "new": ["Fog: cloudy\nLate"], "note": ["n"]})
    app("/", {"post_id": ["p1"], "theme": ["Fog"], "new": ["fog"], "against": ["Late"]})  # not a second theme
    assert reading_page.themes(log) == {"Fog": "cloudy", "Late": ""}
    assert log.of("read")[1]["themes"] == ["Fog"] and log.of("read")[1]["against"] == ["Late"]
    app("/", {"undo": ["1"]})
    assert 'value="p1"' in app("/", {})[1] and 'value="Fog" checked' in app("/", {})[1]
    app("/themes", {"name": ["Late"], "into": ["Always late\nTime blind"], "reason": ["two things"]})
    app("/themes", {"name": ["Fog"], "into": [""], "reason": [""]})  # no reason: refused
    assert list(reading_page.themes(log)) == ["Fog", "Always late", "Time blind"]
    assert local_page.Log(tmp_path / "log.jsonl").events == log.events


def test_reading_stops_after_two_batches_in_a_row_with_nothing_new(page):
    app, log, order = page
    app("/", {"expectations": ["x"]})
    for n, post_id in enumerate(order[:175]):
        assert not reading_page.finished(order, log), n
        app("/", {"post_id": [post_id], "new": ["Early" if n < 100 else "Late one" if n == 110 else ""]})
    assert reading_page.finished(order, log) and "Done reading" in app("/", {})[1]


def test_page_answers_only_this_computer_and_its_own_forms(monkeypatch):
    seen, servers = [], []

    class Server(local_page.HTTPServer):
        def serve_forever(self):
            servers.append(self)

    monkeypatch.setattr(local_page, "HTTPServer", Server)
    local_page.serve(lambda path, form: (seen.append(form), ("", "<form></form>"))[1], 0, "t")
    server = servers[0]
    threading.Thread(target=lambda: local_page.BaseHTTPRequestHandler and super(Server, server).serve_forever(), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        body = urllib.request.urlopen(url).read().decode()
        token = body.split('name="token" value="')[1].split('"')[0]
        for data, headers in ((b"a=1", {}), (f"a=1&token={token}".encode(), {"Host": "evil.example"})):
            with pytest.raises(urllib.error.HTTPError, match="403"):
                urllib.request.urlopen(urllib.request.Request(url, data, headers))
        urllib.request.urlopen(url, f"a=1&token={token}".encode())
        assert [f for f in seen if f] == [{"a": ["1"]}]
    finally:
        server.shutdown()
        server.server_close()


# ── One answer per author, and the analysis ──────────────────────────────────

import analysis  # noqa: E402
import authors  # noqa: E402
from authors import HAS, NOT, NOT_STATED, SUSPECTS, Effect  # noqa: E402

CDS = frozenset({"daydreams", "slow thinking", "cds overall"})


def e(domain="daydreams", direction="improved", attribution="target", after=False):
    return Effect(domain, direction, attribution, after)


@pytest.mark.parametrize(("effects", "result"), [
    # the plan's table, row by row
    ([e(), e("slow thinking", "no_change")], "improved"),
    ([e(), e("slow thinking", "worsened")], "mixed"),
    ([e(direction="worsened"), e("slow thinking", "no_change")], "worsened"),
    ([e(direction="no_change")], "no change"),
    ([e(), e(direction="no_change")], "mixed"),  # the same symptom, at another time or dose
    ([e(), e("side effect", "worsened")], "improved"),
    ([e(attribution="stack")], "combination only"),
    ([e(direction="worsened", after=True)], "after stopping only"),
    ([e("overall", "no_change")], "no CDS symptom"),
    ([e("overall", "improved")], "no CDS symptom"),
    # and what follows from it
    ([e("cds overall")], "improved"),
    ([e("anxiety")], "no CDS symptom"),
    ([e(), e(direction="worsened", after=True)], "improved"),
    ([e(direction="mixed")], "mixed"),
    ([e(direction="no_change"), e(attribution="stack")], "no change"),
    ([e(attribution="unclear")], "not credited"),
    ([e(direction="worsened", attribution="stack")], "not credited"),
    ([e(attribution="other compound")], "no CDS symptom"),
    ([], "no CDS symptom"),
])
def test_treatment_outcome_follows_the_plans_table(effects, result):
    assert authors.treatment_outcome(effects, CDS).result == result


def test_side_effects_and_verdicts_are_kept_beside_the_outcome():
    outcome = authors.treatment_outcome([e(), e("side effect", "worsened"), e("overall", "no_change")], CDS)
    assert (outcome.result, outcome.side_effects, outcome.verdict) == ("improved", True, "did nothing")
    assert authors.treatment_outcome([e("overall"), e("overall", "worsened")], CDS).verdict == "mixed"


@pytest.mark.parametrize(("posts", "status"), [
    ([], NOT_STATED),
    ([(1, "a", {SUSPECTS: "reports"}), (2, "b", {HAS: "reports"})], HAS),
    ([(2, "a", {NOT: "reports"}), (1, "b", {HAS: "reports"})], NOT),
    ([(1, "a", {HAS: "reports"}), (2, "b", {"daydreams": "reports"})], HAS),  # a later post that says nothing changes nothing
    ([(1, "a", {HAS: "denies"})], NOT),
    ([(1, "a", {HAS: "reports", SUSPECTS: "reports"})], HAS),
    ([(1, "a", {HAS: "denies", SUSPECTS: "reports"})], SUSPECTS),
    ([(1, "a", {HAS: "reports", NOT: "reports"})], NOT),
])
def test_status_is_the_latest_statement(posts, status):
    assert authors.cds_status(posts) == status


def test_small_cells_and_rare_harms():
    assert analysis.share(5, 9) == {"shown": "too few reports"}
    assert analysis.share(6, 10) == {"shown": "count", "k": 6, "n": 10}
    cell = analysis.share(15, 30)
    assert (cell["shown"], cell["share"], cell["low"], cell["high"]) == ("percent", 0.5, 0.3315, 0.6685)
    assert analysis.harm(2, 5)["shown"] == "reported by fewer than 10" and analysis.harm(0, 50)["shown"] == "none reported"
    table = analysis.outcomes(analysis.Counter({"improved": 20, "mixed": 4, "worsened": 3, "no change": 13}))
    assert "k" not in table["mixed"] and "k" not in table["worsened"] and table["mixed or worsened"]["k"] == 7
    assert analysis.who(analysis.Counter({"a": 12, "b": 3}), 40) == {"a": analysis.share(12, 40), "other, each under 10": {"shown": "hidden"}}


def test_holm_and_error_correction():
    assert analysis.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert analysis.corrected(60, 100, {"improved_recall": 1, "not_improved_recall": 1}) == 0.6
    assert analysis.corrected(62, 100, {"improved_recall": 0.9, "not_improved_recall": 0.8}) == 0.6  # 0.6*0.9 + 0.4*0.2 = 0.62
    assert analysis.corrected(5, 10, {"improved_recall": 0.9, "not_improved_recall": 0.9}) is None


CODEBOOK = f"""
[[label]]
name = "{HAS}"
group = "status"
means = "m"
[[label]]
name = "{SUSPECTS}"
group = "status"
means = "m"
[[label]]
name = "{NOT}"
group = "status"
means = "m"
[[label]]
name = "daydreams"
group = "daydreaming"
means = "They
 daydream"
[[label]]
name = "tires easily"
group = "low activity"
means = "m"
[[label]]
name = "brain fog"
group = "other symptom"
means = "m"
[[label]]
name = "loses jobs"
group = "daily impact"
means = "m"
[[effect]]
name = "cds overall"
means = "m"
[[effect]]
name = "overall"
means = "m"
""".replace('"They\n daydream"', '"""They\n daydream"""')


@pytest.fixture
def study(tmp_path):
    """160 made-up authors. Atomoxetine: 60 improved, 20 no change, 20 "did nothing"; on methylphenidate 40 of the improved
    report no change. One is a minor, one says they don't have CDS, and the shared "deleted" account posts too."""
    book, path = tmp_path / "codebook.toml", tmp_path / "study.db"
    book.write_text(CODEBOOK)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript((ROOT / "schema.sql").read_text())
    conn.executemany("INSERT INTO extraction_runs (run_id, run_at, commit_hash, extraction_type, config) VALUES (?, 0, 'x', ?, '{}')",
                     [(1, "treatment_sentiment"), (2, "report_effects"), (3, "post_labels"), (4, "demographics")])
    conn.executemany("INSERT INTO treatment (id, canonical_name) VALUES (?, ?)", [(1, "atomoxetine"), (2, "methylphenidate"), (3, "lisdexamfetamine")])

    def report(user, drug, *effects):
        n = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO users VALUES (?, 'SCT', 0)", (user,))
        conn.execute("INSERT INTO posts (post_id, user_id, body_text, post_date, scraped_at) VALUES (?, ?, 'x', 1700000000, 0)", (f"p{n}", user))
        conn.executemany("INSERT INTO post_runs VALUES (?, ?)", [(3, f"p{n}"), (4, f"p{n}")])
        if drug:
            rid = conn.execute("INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength) VALUES (1, ?, ?, ?, 'neutral', 'n/a')",
                               (f"p{n}", user, drug)).lastrowid
            conn.execute("INSERT INTO report_runs VALUES (2, ?)", (rid,))
            conn.executemany("INSERT INTO report_effects (report_id, run_id, ordinal, domain, symptom, direction, attribution, quote, after_stopping) "
                             "VALUES (?, 2, 0, ?, 's', ?, 'target', 'q', 0)", [(rid, *x) for x in effects])
        return f"p{n}"

    def label(post, *labels):
        conn.executemany("INSERT INTO post_labels VALUES (3, ?, ?, 'reports', 'q')", [(post, l) for l in labels])

    for i in range(60):
        label(report(f"a{i}", 1, ("daydreams", "improved")), HAS, "daydreams", "tires easily")
    for i in range(40):
        report(f"a{i}", 2, ("daydreams", "no_change"))
    for i in range(20):
        report(f"n{i}", 1, ("daydreams", "no_change"))
        report(f"d{i}", 1, ("overall", "no_change"))
        report(f"f{i}", 1, ("brain fog", "no_change"))
    for i in range(37):
        label(report(f"s{i}", None), SUSPECTS, "loses jobs")
    for user in ("minor", "nocds", "deleted"):
        label(report(user, 1, ("daydreams", "worsened")), NOT if user == "nocds" else HAS)
    conn.execute("INSERT INTO user_profiles (user_id, run_id, age, ever_minor) VALUES ('minor', 4, 16, 1)")
    conn.commit()
    yield conn, book, path
    conn.close()


def test_analysis_finds_what_was_planted(study, tmp_path):
    conn, book, path = study
    results = analysis.analyse(conn, book, {"improved_recall": 1.0, "not_improved_recall": 1.0})
    assert results["authors"] == 157  # not the minor, the one without CDS, or "deleted"
    assert (results["status"][HAS]["k"], results["status"][SUSPECTS]["k"]) == (60, 37)
    main = results["treatments"]["atomoxetine"]["main"]["all eligible r/SCT authors"]
    assert (main["took"]["k"], main["cds_effect_of_took"]["k"]) == (120, 80)
    assert main["outcomes_of_cds_effect"]["improved"]["share"] == 0.75 == main["improved_corrected"]
    assert main["no_symptom_named_of_took"]["did nothing"]["k"] == 20
    assert main["outcomes_of_cds_effect"]["worsened"]["shown"] == "none reported"
    fog = results["treatments"]["atomoxetine"]["repeated_with"]["brain fog counted as a CDS symptom"]
    assert fog["outcomes_of_cds_effect"]["improved"]["n"] == 100
    one, two, three = results["predictions"]
    assert (one["estimate"]["k"], one["estimate"]["n"]) == (60, 80)
    assert (one["stricter_count"]["estimate"]["n"], one["stricter_count"]["answer"]) == (100, "inconclusive")  # 60 of 100
    assert one["answer"].startswith("not supported")  # so the plan says not to call it supported
    assert two["answer"] == "inconclusive" and two["estimate"] == {"shown": "too few reports"}
    assert (three["estimate"]["k"], three["estimate"]["n"], three["answer"]) == (40, 40, "supported")
    impact = results["labels"]["suspect CDS"]["loses jobs"]
    assert impact["group"] == "daily impact" and impact["reports"]["share"] == 1.0
    assert results["symptoms_together"] == [{"pair": ["daydreams", "tires easily"], "authors_ever": 60, "authors_same_post": 60}]
    out = tmp_path / "r.json"
    out.write_text(json.dumps(results))
    assert "a0" not in out.read_text() and '"p0"' not in out.read_text()  # aggregates only


def test_a_prediction_the_stricter_count_overturns_is_not_called_supported(study):
    conn, book, _ = study
    people = [authors.Author(f"x{i}", "1", outcomes={"atomoxetine": authors.Outcome("improved" if i < 60 else "no change")}) for i in range(80)]
    people += [authors.Author(f"y{i}", "1", outcomes={"atomoxetine": authors.Outcome("no CDS symptom", verdict="did nothing", unhelped=True)}) for i in range(60)]
    first = analysis.predictions(people)[0]
    assert first["stricter_count"]["answer"] != "supported" and first["answer"].startswith("not supported")


def test_unread_posts_stop_the_count_and_leave_their_author_out(study, capsys):
    conn, book, _ = study
    groups, _ = authors.load_codebook(book)
    sct_data.require_complete(conn, authors.DRUGS)
    conn.execute("DELETE FROM post_runs WHERE run_id = 4 AND post_id = (SELECT MIN(post_id) FROM posts WHERE user_id = 'a1')")
    assert "a1" not in authors.load_authors(conn, groups) and "a2" in authors.load_authors(conn, groups)  # may be a minor
    conn.execute("DELETE FROM report_runs WHERE report_id <= 5")
    with pytest.raises(SystemExit, match="unread"):
        sct_data.require_complete(conn, authors.DRUGS)
    assert "effects 5 of " in capsys.readouterr().out


def test_effects_beyond_cds_count_as_reporting_something():
    cds = frozenset(["daydreams"])
    outcome = lambda *e: authors.treatment_outcome([authors.Effect(*e, False)], cds)  # noqa: E731
    assert outcome("other effect", "improved", "target").reported and not outcome("daydreams", "improved", "other compound").reported


def test_side_effects_are_named_and_rare_ones_not_counted():
    def person(i, *symptoms):
        return authors.Author(f"x{i}", "1", effects={"atomoxetine": [authors.Effect("side effect", "worsened", "target", False, s) for s in symptoms]})
    people = [person(i, "nauseous all day", "upset stomach") for i in range(30)] + [person(30, "racing heart"), person(31, "purple toes")]
    found = analysis.side_effects(people, "atomoxetine")
    assert (found["nausea or stomach problems"]["k"], found["nausea or stomach problems"]["n"]) == (30, 32)
    rare = {"shown": "reported by fewer than 10"}
    assert found["heart rate or blood pressure"] == rare == found["another side effect"]
    names = {s: next((n for n, p in analysis.SIDE_EFFECTS.items() if p.search(s)), None) for s in
             ("couldn't sleep", "sleepiness", "loss of appetite", "emotional blunting", "low libido", "evening crash", "sleeping badly", "asleep")}
    assert list(names.values()) == ["sleep problems", "tiredness or sleepiness", "appetite or weight", "low mood or feeling flat",
                                    "sexual or urinary problems", "crash as it wears off", "sleep problems", "sleep problems"]


def test_a_lone_hidden_harm_count_cannot_be_subtracted():
    group = lambda name, worse, side: [authors.Author(f"{name}{i}", "1", outcomes={"atomoxetine": authors.Outcome(  # noqa: E731
        "worsened" if i < worse else "improved" if i < 40 else "mixed", side_effects=i < side)}) for i in range(60)]
    tables = [analysis.treatment(group(n, w, s), "atomoxetine") for n, w, s in (("a", 3, 2), ("b", 12, 15), ("c", 30, 20))]
    one, two, three = analysis.protect(tables)
    assert one["side_effect_of_took"] == {"shown": "reported by fewer than 10"}
    assert "k" not in two["side_effect_of_took"] and three["side_effect_of_took"]["k"] == 20
    assert "k" not in two["outcomes_of_cds_effect"]["worsened"] and "k" not in two["outcomes_of_cds_effect"]["mixed"]
    assert two["outcomes_of_cds_effect"]["mixed or worsened"]["k"] == 32 and three["outcomes_of_cds_effect"]["worsened"]["k"] == 30


def harm_tables(**harmed):
    """Treatment tables for groups of 60 who took atomoxetine, of whom so many had a side effect and gave a "worse" verdict."""
    people = {g: [authors.Author(f"{g}{i}", "1", outcomes={"atomoxetine": authors.Outcome("improved", side_effects=i < k, verdict="made things worse" if i < k else None)})
                  for i in range(60)] for g, k in harmed.items()}
    return {g: analysis.treatment(p, "atomoxetine") for g, p in people.items()}, lambda *g: analysis.treatment(sum((people[x] for x in g), []), "atomoxetine")


@pytest.mark.parametrize("where", [("side_effect_of_took",), ("side_effect_of_improved",), ("no_symptom_named_of_took", "made things worse")])
def test_a_hidden_harm_count_cannot_be_worked_out_from_nested_groups(where):
    shown = lambda table: "k" in analysis.harm_cell(table, where)  # noqa: E731
    tables, added = harm_tables(has=20, suspects=15, silent=4)
    joint = added("has", "suspects")
    analysis.protect([joint, tables["silent"]])
    assert not shown(joint) and shown(added("has", "suspects", "silent"))  # else 39 - 35 would give the 4 away
    analysis.protect([tables["has"], tables["suspects"]], total=joint)
    assert shown(tables["has"]) and not shown(tables["suspects"])  # else 20 + 15 would bring the 35 back

    tables, added = harm_tables(has=20, suspects=15, silent=12)  # nothing is rare, so nothing is hidden
    joint = added("has", "suspects")
    analysis.protect([joint, tables["silent"]])
    analysis.protect([tables["has"], tables["suspects"]], total=joint)
    assert shown(joint) and shown(tables["has"]) and shown(tables["suspects"])


def test_a_verdict_counts_even_from_someone_who_names_a_symptom_elsewhere():
    people = [authors.Author(f"x{i}", "1", outcomes={"atomoxetine": authors.Outcome("improved", verdict="did nothing" if i < 12 else None)}) for i in range(40)]
    assert analysis.treatment(people, "atomoxetine")["no_symptom_named_of_took"]["did nothing"]["k"] == 12


def test_overall_verdicts_count_each_author_once():
    said = [{"positive"}] * 20 + [{"negative"}] * 12 + [{"positive", "negative"}] * 5 + [{"mixed"}] * 3 + [None] * 10  # the last took it, and gave no verdict
    people = [authors.Author(f"x{i}", "1", outcomes={"atomoxetine": authors.Outcome("no CDS symptom")}, sentiment={"atomoxetine": s} if s else {}) for i, s in enumerate(said)]
    result = analysis.sentiment(people, "atomoxetine")
    assert (result["verdict_of_took"]["k"], result["verdict_of_took"]["n"]) == (40, 50)
    assert [(result[v]["k"], result[v]["n"]) for v in ("positive", "mixed", "negative")] == [(20, 40), (8, 40), (12, 40)]


def test_effect_domains_come_from_the_codebook(study):
    _, book, _ = study
    assert authors.effect_domains(book).splitlines() == [
        "daydreams | They daydream", "tires easily | m", "brain fog | m", "cds overall | m", "overall | m"]


# ── The pilot ────────────────────────────────────────────────────────────────

import random  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import coding_page  # noqa: E402
import pilot  # noqa: E402


def test_pick_gives_every_post_its_stated_chance():
    flags = {f"c{i}": {"common"} for i in range(300)} | {f"r{i}": {"rare", "common"} for i in range(20)} | {"none": set()}
    rng, runs, hits = random.Random(0), 3000, pilot.Counter()
    for _ in range(runs):
        picked = pilot.pick(flags, dict.fromkeys(flags, 0.5), 60, rng)
        assert len(picked) in (59, 60, 61) and "none" not in picked
        hits.update(picked.keys())
    assert all(hits[f"r{i}"] == runs for i in range(20))  # a rare label's posts are all taken
    stated = picked[next(p for p in picked if p.startswith("c"))] / 0.5  # 0.5 is the chance of being pooled
    assert sum(hits[f"c{i}"] for i in range(300)) / 300 / runs == pytest.approx(stated, rel=0.02)


def test_alpha_matches_a_worked_example():
    # Krippendorff's two-coder yes/no example: 10 units, 4 disagreements, 14 zeros and 6 ones -> 0.095
    a = [0, 1, 0, 0, 0, 0, 0, 0, 1, 0]
    b = [1, 1, 1, 0, 0, 1, 0, 0, 0, 0]
    assert pilot.alpha(a, b) == pytest.approx(0.095, abs=0.001)
    assert pilot.alpha([True, False], [True, False]) == 1 and pilot.alpha([False], [False]) is None


def test_the_drug_check_compares_results_drug_by_drug():
    a, b = "atomoxetine", "methylphenidate"
    truth = {"p": {f"took {a}", f"improved on {a}"}, "q": {f"took {a}"}, "r": {f"took {b}", f"worsened on {b}"}}
    other = {"p": {f"took {b}", f"improved on {b}"}, "q": {f"took {a}"}, "r": {f"took {b}", f"worsened on {b}"}}
    found = pilot.compare_drugs(truth, other, {"p": 1, "q": 1, "r": 2})
    assert found["improved"]["recall"]["value"] == 0 and found["not improved"]["recall"]["value"] == 1  # the right result on the wrong drug is wrong
    assert found["same result"] == found["same result"] | {"value": .6, "posts": 4}  # p disagrees on both drugs


def test_scores_are_weighted_and_small_fields_are_not_validated():
    eli = {f"p{i}": {"x"} if i < 40 else set() for i in range(80)}
    model = {f"p{i}": {"x"} if i < 30 or i >= 78 else set() for i in range(80)} | {"q": set()}
    weights = {p: 3.0 if p in ("p30", "p31") else 1.0 for p in eli}
    eli["q"] = {"x"}
    r = pilot.score_fields({"x": "theme"}, eli, model, weights, ["q"], {p: eli[p] for p in list(eli)[:60]})["x"]
    assert r["precision"]["value"] == 0.937 and r["recall"]["value"] == 0.681  # rounded down
    assert (r["self_agreement"], r["result"], r["random_posts"]["model_missed"]) == (1.0, "fails", 1)
    assert pilot.score_fields({"y": "theme"}, eli, model, weights, [], {})["y"]["result"].startswith("not validated")


def test_facts_of_one_post():
    groups = {"daydreams": "daydreaming", "brain fog": "other symptom", "loses jobs": "daily impact"}
    assert pilot.facts(dict.fromkeys(["daydreams", "loses jobs", "gone"], "reports"), {"atomoxetine": "improved", "methylphenidate": "no CDS symptom"}, groups) == {
        "daydreams", "any daydreaming symptom", "loses jobs", "took atomoxetine", "took methylphenidate", "improved on atomoxetine"}


def test_pilot_corpus_keeps_only_the_pilot_and_its_context(tmp_path, monkeypatch):
    db, reading, out = tmp_path / "all.db", tmp_path / "reading", tmp_path / "pilot"
    with sqlite3.connect(db) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO users VALUES (?, 'SCT', 0)", [(f"u{i}",) for i in range(300)])
        for i in range(300):  # each author starts a thread and answers the next one
            conn.execute("INSERT INTO posts (post_id, user_id, title, body_text, post_date, scraped_at) VALUES (?,?,'t',?,1,0)", (f"a{i}", f"u{i}", "Strattera helped" if i % 3 == 0 else "hello"))
        conn.executemany("INSERT INTO posts (post_id, parent_id, user_id, body_text, post_date, scraped_at) VALUES (?,?,?,'reply',2,0)", [(f"b{i}", f"a{(i + 1) % 300}", f"u{i}") for i in range(300)])
    reading.mkdir()
    (reading / "items.jsonl").write_text('{"post_id": "a0", "user_id": "u0"}\n')
    (reading / "log.jsonl").write_text('{"kind": "read", "post_id": "a0"}\n')
    monkeypatch.setattr(pilot, "POOL", {"drug": 40, "other": 40})
    monkeypatch.setattr(pilot, "AUDIT_AUTHORS", 8)
    monkeypatch.setattr(pilot, "AUDIT_MIN_DRUG", 4)
    pilot.corpus(db, reading, out)
    design = json.loads((out / "design.json").read_text())
    with sct_data.read_only(out / "pilot.db") as conn:
        users = {u for (u,) in conn.execute("SELECT DISTINCT user_id FROM posts WHERE user_id != 'deleted'")}
        n = conn.execute("SELECT COUNT(*) FROM posts WHERE user_id != 'deleted'").fetchone()[0]
        assert "u0" not in users and not list(conn.execute("PRAGMA foreign_key_check"))
        assert conn.execute("SELECT COUNT(*) FROM posts WHERE user_id = 'deleted' AND post_id NOT IN (SELECT parent_id FROM posts WHERE parent_id IS NOT NULL)").fetchone() [0] == 0
    assert n == 80 + 2 * len(design["audit_authors"])
    assert {p["stratum"] for p in design["pool"].values()} == {"drug", "other"}
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM posts").fetchone() == (600,)  # the corpus itself is untouched

    pilot.corpus(db, reading, tmp_path / "pilot_2", after=(out,), size=10)  # a fresh sample after a prompt changed
    second = json.loads((tmp_path / "pilot_2" / "design.json").read_text())
    assert not pilot.pilot_authors(tmp_path / "pilot_2") & (users | {"u0"})
    assert len(second["pool"]) == 20 and second["seed"] != design["seed"]


GROUPS = {HAS: "status", SUSPECTS: "status", NOT: "status", "daydreams": "daydreaming", "loses jobs": "daily impact"}


def test_coding_asks_one_thing_at_a_time_and_comes_back_after_two_weeks(tmp_path):
    log, now = local_page.Log(tmp_path / "codes.jsonl"), [datetime.now(timezone.utc)]
    made_up = [{"post_id": f"p{i}", "text": f"text {i}", "replying_to": ""} for i in range(2)]
    people = [{"author": 1, "posts": made_up}]
    make = lambda what: coding_page.make_app(made_up, people, log, GROUPS, dict.fromkeys(GROUPS, "m"), what, lambda: now[0])  # noqa: E731
    app = make("posts")

    def answer(key, step, *values, **extra):
        app("/", {"key": [key], "step": [step], **({"answer": list(values)} if values else {}), **extra})

    assert "Do they say they have CDS" in app("/", {})[1]
    answer("p0", "status", HAS)
    answer("p0", "status", HAS)  # a double click changes nothing
    answer("p0", "symptoms", "daydreams")
    answer("p0", "themes")
    answer("p0", "drugs", "atomoxetine", "methylphenidate")
    answer("p0", "result:atomoxetine", "improved")
    assert "What did methylphenidate do" in app("/", {})[1]
    answer("p0", "result:methylphenidate", "", back=["1"])
    answer("p0", "result:atomoxetine", "mixed")
    answer("p0", "result:methylphenidate", "no change")
    answer("p1", "status", nothing=["1"])
    assert "All done" in app("/", {})[1]
    assert [(e["post_id"], e["labels"], e["took"]) for e in log.of("coded")] == [
        ("p0", ["daydreams", HAS], {"atomoxetine": "mixed", "methylphenidate": "no change"}), ("p1", [], {})]
    app = make("again")
    assert "Not yet" in app("/", {})[1]
    now[0] += timedelta(days=15)
    page = app("/", {})[1]
    assert "text" in page and "checked" not in page  # nothing carried over from the first time
    app = make("authors")
    assert "1 of 2" in app("/", {})[1]
    answer("author-1", "status", nothing=["1"])
    assert log.of("author") == [log.events[-1]] and log.events[-1]["status"] == NOT_STATED


def test_a_person_codes_some_of_the_pilot_and_nothing_passes_on_one_coding(study, tmp_path, capsys):
    conn, book, _ = study
    source, folder = tmp_path / "pilot", tmp_path / "by_hand"
    source.mkdir()
    conn.execute("VACUUM INTO ?", (str(source / "pilot.db"),))
    groups, _ = pilot.load_codebook(book)
    found = pilot.model_facts(conn, groups)
    posts = sorted(found)
    line = lambda kind, p, **extra: json.dumps({"kind": kind, "post_id": p, "labels": [l for l in found[p] if l in groups], "took": {}, **extra}) + "\n"  # noqa: E731
    (source / "items.jsonl").write_text("".join(json.dumps({"post_id": p, "text": "t", "replying_to": ""}) + "\n" for p in posts))
    (source / "codes.jsonl").write_text("".join(line("coded", p) for p in posts))
    (source / "weights.json").write_text(json.dumps({"weights": dict.fromkeys(posts, 2.0), "random": [], "audit": []}))
    (source / "design.json").write_text('{"seed": 1}')
    before = {f.name: f.read_bytes() for f in source.iterdir() if f.suffix != ".db"}

    pilot.hand_draw(source, folder, book, 60)
    items = [json.loads(l) for l in (folder / "items.jsonl").read_text().splitlines()]
    weights = json.loads((folder / "weights.json").read_text())["weights"]
    assert len(items) == len({i["post_id"] for i in items}) == 60 and {i["post_id"] for i in items} == set(weights) and min(weights.values()) >= 2
    assert all(set(i) == {"post_id", "text", "replying_to"} for i in items)  # nothing a model said
    with pytest.raises(SystemExit, match="drawn once"):
        pilot.hand_draw(source, folder, book, 60)
    with pytest.raises(SystemExit, match="nothing coded"):
        pilot.hand_score(source, folder, book)

    first = [i["post_id"] for i in items[:40]]  # stopping early
    (folder / "codes.jsonl").write_text("".join(line("coded", p) for p in first))
    pilot.hand_score(source, folder, book)
    report = json.loads((folder / "by_hand_40_coded_0_again.json").read_text())
    assert report["posts"] == 40 and "passes" not in {r["result"] for who in ("extraction", "coding") for r in report[who].values()}
    either = report["extraction"][pilot.EITHER]
    assert either["true_examples"] == sum(bool({HAS, SUSPECTS} & found[p]) for p in first) and either["precision"]["value"] == either["recall"]["value"] == 1
    assert before == {f.name: f.read_bytes() for f in source.iterdir() if f.suffix != ".db"}


def test_a_pilot_is_scored_only_on_its_whole_sample(study, tmp_path, capsys):
    conn, book, _ = study
    conn.execute("VACUUM INTO ?", (str(tmp_path / "pilot.db"),))
    posts = sorted(pilot.model_facts(conn, pilot.load_codebook(book)[0]))
    (tmp_path / "weights.json").write_text(json.dumps({"weights": dict.fromkeys(posts[5:], 1.0), "random": posts[:5], "audit": []}))
    line = lambda kind, p: json.dumps({"kind": kind, "post_id": p, "labels": [], "took": {}}) + "\n"  # noqa: E731

    def score(coded, again):
        (tmp_path / "codes.jsonl").write_text("".join([line("coded", p) for p in coded] + [line("recoded", p) for p in again]))
        pilot.score(tmp_path, book)
    with pytest.raises(SystemExit, match=f"3 of the {len(posts)} drawn posts are not coded"):
        score(posts[3:], posts[:100])
    with pytest.raises(SystemExit, match="only 2 posts are coded twice"):
        score(posts, posts[:2])
    assert not (tmp_path / "report.json").exists()
    score(posts, [])  # the second round has not started: nothing can pass yet
    score(posts, posts[:100])
    assert (tmp_path / "report.json").exists()


def test_a_score_just_under_the_mark_is_not_rounded_up_to_it():
    assert pilot.weighted_share([(True, .7996), (False, .2004)])["value"] == .799
    assert pilot.weighted_share([(True, 4.0), (False, 1.0)])["value"] == .8


def test_condition_spellings_go_to_the_right_group():
    found = lambda name: set(analysis.other_conditions([("u", name)]))  # noqa: E731
    assert found("trichotillomania") == {"trichotillomania"} and found("hypomanic episodes") == {"mania or hypomania"}
    assert found("manic depressive episode") == {"bipolar disorder"} and found("AD/HD") == {"ADHD or ADD"}
    assert found("social-anxiety") == {"social anxiety"}
