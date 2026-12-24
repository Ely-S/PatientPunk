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
        conn.execute("INSERT INTO post_runs VALUES (3, ?)", (f"p{n}",))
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
    people += [authors.Author(f"y{i}", "1", outcomes={"atomoxetine": authors.Outcome("no CDS symptom", verdict="did nothing")}) for i in range(60)]
    first = analysis.predictions(people)[0]
    assert first["stricter_count"]["answer"] != "supported" and first["answer"].startswith("not supported")


def test_effect_domains_come_from_the_codebook(study):
    _, book, _ = study
    assert authors.effect_domains(book).splitlines() == [
        "daydreams | They daydream", "tires easily | m", "brain fog | m", "cds overall | m", "overall | m"]
