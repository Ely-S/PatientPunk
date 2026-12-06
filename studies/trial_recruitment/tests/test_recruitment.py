"""The trial-recruitment search with synthetic posts and stubbed replies: no network, no API calls."""
import json
from contextlib import closing
from datetime import UTC, datetime

import pytest
from recruitment import build, fetch, patient_role
from recruitment.build import _load_links, _load_mentions, open_database
from recruitment.search import Criteria, load_people, search

import extract_demographics_conditions as demographics
from utilities import LLMParseError


def claim(value, evidence="quote"):
    return {"value": value, "evidence": evidence}


CARER_REPLY = {
    "role": claim("carer", "my dad"), "relation": claim("Father", "my dad"), "deceased": claim(True, "we lost him"),
    "age": claim(67, "my dad (67)"), "sex": claim("male", "my dad"),
    "conditions": [{"name": "PDAC", "evidence": "stage 4 PDAC"}],
}


# ── Reading a post ────────────────────────────────────────────────────────────

def test_a_carers_reply_keeps_what_it_says_about_the_patient():
    assert patient_role.parse_reply(json.dumps(CARER_REPLY)) == [
        ("role", "carer", "my dad"), ("relation", "father", "my dad"), ("deceased", "true", "we lost him"),
        ("age", "67", "my dad (67)"), ("sex", "male", "my dad"), ("condition", "pancreatic cancer", "stage 4 PDAC")]


def test_a_patients_reply_keeps_only_the_role():
    reply = CARER_REPLY | {"role": claim("patient", "my Whipple")}
    assert patient_role.parse_reply(json.dumps(reply)) == [("role", "patient", "my Whipple")]


@pytest.mark.parametrize("reply", [
    {"role": {"value": "carer"}},                                        # no quote
    {"role": claim("bystander")},
    {"role": claim("carer", "your mom"), "relation": claim("mother", "your mom")},           # the reader's patient
    {"role": claim("carer", "as a caregiver"), "relation": claim("grandfather", "your Grandfather")},
])
def test_a_reply_without_a_quoted_role_states_nothing(reply):
    assert patient_role.parse_reply(json.dumps(reply)) == []


def test_a_quote_that_names_the_readers_relative_beside_the_authors_own_is_kept():
    reply = {"role": claim("carer", "My mom is close to your dad's age"), "relation": claim("mother", "My mom")}
    assert [name for name, *_ in patient_role.parse_reply(json.dumps(reply))] == ["role", "relation"]


@pytest.mark.parametrize("deceased", [claim("false", "we might lose him"), claim(True, "So sorry your husband passed")])
def test_a_death_only_feared_or_in_the_readers_family_is_left_out(deceased):
    claims = patient_role.parse_reply(json.dumps(CARER_REPLY | {"deceased": deceased}))
    assert "deceased" not in [name for name, *_ in claims]


@pytest.mark.parametrize("reply", ['{"answer": 1}', '{"role": "carer", "relation": "father"}'])
def test_a_reply_without_the_expected_fields_or_with_an_unquoted_role_is_asked_again(reply):
    with pytest.raises(LLMParseError):
        patient_role.parse_reply(reply)


def test_a_quote_the_post_does_not_contain_is_asked_again():
    reply = json.dumps({"role": claim("carer", "My dad\nwas diagnosed"), "relation": claim("father", "my dad")})
    assert len(patient_role.parse_reply(reply, "my dad was diagnosed in May")) == 2  # case and line breaks aside
    with pytest.raises(LLMParseError):
        patient_role.parse_reply(reply, "My father was diagnosed in May")


def test_a_quote_with_a_straightened_apostrophe_still_matches():
    reply = json.dumps({"role": claim("carer", "my dad's surgeon"), "relation": claim("father", "my dad")})
    assert len(patient_role.parse_reply(reply, "Today my dad’s surgeon called")) == 2


def test_the_prompt_asks_for_every_field_the_parser_reads():
    assert all(f"- {name}:" in patient_role.PROMPT for name in ("role", "relation", "deceased", "age", "sex", "conditions"))
    assert patient_role.PROMPT.endswith("Post:\n")


# ── A small database ─────────────────────────────────────────────────────────

def day(n: int) -> int:
    return int(datetime(2026, 1, n, tzinfo=UTC).timestamp())


POSTS = [  # (post_id, user_id, day, body)
    ("p1", "patient", 1, "I'm 58F in Texas with pancreatic cancer, on gemcitabine. Stage IV."),
    ("c1", "carer", 2, "My dad (67) has pancreatic cancer and starts FOLFIRINOX. I'm 34 with asthma."),
    ("c2", "carer", 3, "Dad is still doing well."),
    ("c3", "carer", 4, "My mom (70) has diabetes."),
    ("w1", "widow", 5, "We lost my husband to pancreatic cancer."),
    ("u1", "lurker", 6, "Thinking of you all."),
    ("d1", "deleted", 7, "My wife has pancreatic cancer."),
]
OWN_CLAIMS = [  # demographic_claims: what authors say about themselves
    ("p1", "age", "58", "I'm 58F"), ("p1", "sex", "F", "I'm 58F"), ("p1", "state", "Texas", "in Texas"),
    ("c1", "age", "34", "I'm 34"),
]
OWN_CONDITIONS = [("patient", "p1", "pancreatic cancer", "severe", "with pancreatic cancer"),
                  ("carer", "c1", "asthma", None, "with asthma")]
PATIENT_CLAIMS = [  # patient_claims: what posts say about their patient
    ("p1", "role", "patient", "with pancreatic cancer"),
    ("c1", "role", "carer", "My dad"), ("c1", "relation", "father", "My dad"), ("c1", "age", "67", "My dad (67)"),
    ("c1", "sex", "male", "My dad"), ("c1", "condition", "pancreatic cancer", "has pancreatic cancer"),
    ("c2", "role", "carer", "Dad"), ("c2", "relation", "father", "Dad"),
    ("c3", "role", "carer", "My mom"), ("c3", "relation", "mother", "My mom"), ("c3", "age", "70", "My mom (70)"),
    ("c3", "condition", "diabetes", "has diabetes"),
    ("w1", "role", "carer", "my husband"), ("w1", "relation", "husband", "my husband"),
    ("w1", "deceased", "true", "We lost my husband"), ("w1", "condition", "pancreatic cancer", "to pancreatic cancer"),
]


@pytest.fixture
def conn(tmp_path):
    with closing(open_database(tmp_path / "recruitment.db")) as conn:
        conn.executemany("INSERT INTO users VALUES (?, 'test', 0)", [(user,) for user in {post[1] for post in POSTS}])
        conn.executemany("INSERT INTO posts (post_id, user_id, post_date, body_text, scraped_at) VALUES (?, ?, ?, ?, 0)",
                         [(post_id, user, day(n), body) for post_id, user, n, body in POSTS])
        conn.execute("INSERT INTO extraction_runs VALUES (1, 0, 'test', 'demographics', '{}', 0)")
        conn.executemany("INSERT INTO post_runs VALUES (1, ?)", [(post[0],) for post in POSTS])
        conn.executemany("INSERT INTO demographic_claims VALUES (1, ?, ?, ?, ?)", OWN_CLAIMS)
        conn.executemany("INSERT INTO conditions (run_id, user_id, post_id, condition_type, condition_name, severity, evidence)"
                         " VALUES (1, ?, ?, 'illness', ?, ?, ?)", OWN_CONDITIONS)
        conn.execute("INSERT INTO user_profiles (user_id, run_id, age, sex, location) VALUES"
                     " ('patient', 1, 58, 'female', 'United States / Texas'), ('carer', 1, 34, NULL, NULL)")
        conn.executemany("INSERT INTO patient_claims VALUES (1, ?, ?, ?, ?)", PATIENT_CLAIMS)
        conn.executemany("INSERT INTO treatment (id, canonical_name) VALUES (?, ?)", [(1, "gemcitabine"), (2, "folfirinox"), (3, "metformin")])
        conn.execute("INSERT INTO treatment_reports (run_id, post_id, user_id, drug_id, sentiment, signal_strength)"
                     " VALUES (1, 'p1', 'patient', 1, 'positive', 'strong')")
        _load_mentions(conn, [{"id": "p1", "drugs_direct": ["gemcitabine"]}, {"id": "c1", "drugs_direct": ["folfirinox"]},
                              {"id": "c3", "drugs_direct": ["metformin"]}])
        _load_links(conn, [{"post_id": "p1", "url": "https://reddit.com/r/test/comments/p1/title/", "author": "ann_58",
                            "comments": [{"comment_id": "t1_c1"}]}])
        yield conn


def found(conn, **criteria) -> list[str]:
    return sorted(p.person_id for p in search(conn, load_people(conn), Criteria(**criteria)).people)


# ── Who each person is ───────────────────────────────────────────────────────

def test_a_patient_is_described_by_their_own_profile(conn):
    patient = {p.person_id: p for p in load_people(conn)}["patient"]
    assert (patient.role, patient.age, patient.sex, patient.location) == ("patient", 58, "female", "United States / Texas")
    facts = {(f.field, f.value): f for f in patient.facts}
    assert facts[("condition", "pancreatic cancer")].detail == "severe"
    assert facts[("treatment", "gemcitabine")].detail == "reported: positive"  # their own use outranks the mention
    assert facts[("age", "58")].quote == "I'm 58F"
    assert (patient.url, patient.username) == ("https://reddit.com/r/test/comments/p1/title/", "ann_58")


def test_a_carer_is_described_by_their_patient_not_themselves(conn):
    carer = {p.person_id: p for p in load_people(conn)}["carer"]
    # Most of their posts are about their father, so the post about their mother is left out.
    assert (carer.role, carer.relation, carer.age, carer.sex, carer.deceased) == ("carer", "father", 67, "male", False)
    assert {(f.field, f.value, f.detail) for f in carer.facts if f.field in ("condition", "treatment")} == {
        ("condition", "pancreatic cancer", None), ("treatment", "folfirinox", "mentioned")}


# ── Searching ────────────────────────────────────────────────────────────────

def test_a_search_counts_who_is_left_after_each_criterion(conn):
    result = search(conn, load_people(conn), Criteria(age_min=50, conditions=["pancrea"]))
    assert result.funnel == [
        ("All authors", 4), ("Role: carer or patient", 3), ("Patient not reported to have died", 2),
        ("Author not under 18", 2), ("Age 50 to 200", 2), ("Condition: pancrea", 2)]
    assert result.matched == 2 and result.breakdowns["Role"] == {"patient": 1, "carer": 1}


def test_age_and_sex_are_the_patients_and_place_is_the_authors(conn):
    assert found(conn, age_min=60, age_max=70) == ["carer"]
    assert found(conn, sexes=["female"]) == ["patient"]
    assert found(conn, state="TX", country="usa") == ["patient"]
    assert found(conn, state="TX", include_unknown=True) == ["carer", "patient"]


@pytest.mark.parametrize("ages", [{"age_min": 80, "age_max": 50}, {"age_min": -1}, {"age_max": float("inf")}])
def test_an_age_range_that_could_match_nobody_is_refused(ages):
    with pytest.raises(ValueError):
        Criteria(**ages)


def test_the_deceased_and_unclear_authors_are_left_out_unless_asked_for(conn):
    assert "widow" not in found(conn) and "widow" in found(conn, include_deceased=True)
    assert found(conn, roles=["unclear"]) == ["lurker"]


def test_conditions_and_treatments_match_names_at_the_start_of_a_word(conn):
    assert found(conn, conditions=["cancer"]) == ["carer", "patient"]
    assert found(conn, conditions=["ancer"]) == []
    assert found(conn, conditions=["PDAC"], severities=["severe"]) == ["patient"]  # an alias; the carer's has no severity
    assert found(conn, conditions=["PDAC"], severities=["severe"], include_unknown=True) == ["carer", "patient"]
    assert found(conn, conditions=["pancreatic cancer", "diabetes"]) == []         # the mother's diabetes isn't the father's
    assert found(conn, treatments=["gemcitabine", "folfirinox"]) == ["carer", "patient"]
    assert found(conn, treatments=["gemcitabine", "folfirinox"], any_treatment=False) == []
    assert found(conn, treatments=["folfirinox"], reported_use_only=True) == []
    assert found(conn, treatments=["metformin"]) == []  # named only in the post about the carer's mother


def test_an_activity_window_counts_back_from_the_newest_post(conn):
    everyone = {"roles": {"patient", "carer", "unclear"}, "include_deceased": True}
    assert found(conn, active_within_days=2, **everyone) == ["carer", "lurker", "widow"]
    assert found(conn, active_within_days=0, **everyone) == ["lurker"]  # the newest day only, not no filter


def test_a_keyword_finds_posts_and_shows_the_words_around_it(conn):
    result = search(conn, load_people(conn), Criteria(keywords=["stage iv ", " "]))  # a blank term would match everyone
    [person] = result.people
    [hit] = [f for f in person.facts if f.field == "keyword"]
    assert person.person_id == "patient" and "Stage IV" in hit.quote


# ── Running the step ─────────────────────────────────────────────────────────

def test_each_post_is_read_once_and_a_failed_read_is_retried(conn, monkeypatch):
    conn.execute("DELETE FROM patient_claims")
    monkeypatch.setattr(patient_role, "get_client", lambda: None)
    fail = {"Dad is still doing well."}
    dad = CARER_REPLY | {"deceased": None, "conditions": [{"name": "PDAC", "evidence": "has pancreatic cancer"}]}

    def llm_call(client, prompt, **kwargs):
        text = prompt.removeprefix(patient_role.PROMPT)
        if any(body in text for body in fail):
            return "not json"
        return json.dumps(dad if "My dad" in text else {"role": None})

    monkeypatch.setattr(demographics, "llm_call", llm_call)
    first = patient_role.run_patient_roles(conn)
    assert (first["posts_read"], first["posts_failed"]) == (5, 1)  # the authorless post is never sent
    assert {field for (field,) in conn.execute("SELECT field FROM patient_claims WHERE post_id = 'c1'")} == {
        "role", "relation", "age", "sex", "condition"}
    fail.clear()
    second = patient_role.run_patient_roles(conn)
    assert (second["posts_read"], second["posts_failed"]) == (1, 0)


# ── Fetching ─────────────────────────────────────────────────────────────────

def test_fetch_pages_through_a_listing_and_brings_in_older_threads(monkeypatch):
    posts = [{"id": f"p{i}", "created_utc": 1000 + i // 3, "author": "ann", "title": "t", "selftext": "",
              "permalink": f"/r/test/comments/p{i}/t/"} for i in range(150)]  # three share each second, also across a page
    comments = [{"id": "k1", "created_utc": 1001, "author": "[deleted]", "body": "hi", "link_id": "t3_old",
                 "parent_id": "t3_old"}]
    older = [{"id": "old", "created_utc": 5, "author": "bob", "title": "old", "selftext": "", "permalink": "/r/test/comments/old/t/"}]

    def get(endpoint, **params):
        if endpoint == "posts/ids":
            return older
        items = posts if endpoint == "posts/search" else comments
        return [item for item in items if params["after"] <= item["created_utc"] < params["before"]][:100]

    monkeypatch.setattr(fetch, "_get", get)
    at = lambda seconds: datetime.fromtimestamp(seconds, UTC)
    corpus = fetch.fetch_corpus("test", at(1000), at(2000))
    assert [post["post_id"] for post in corpus] == ["t3_old"] + [f"t3_p{i}" for i in range(150)]
    assert corpus[0]["comments"] == [{"comment_id": "t1_k1", "body": "hi", "parent_id": "t3_old", "author": None,
                                      "author_hash": None, "created_utc": "1970-01-01T00:16:41+00:00"}]
    assert corpus[1]["author"] == "ann" and len(corpus[1]["author_hash"]) == 64


def test_a_download_tools_files_become_the_same_corpus(tmp_path, monkeypatch):
    post = {"id": "p1", "created_utc": 1000, "author": "ann", "title": "t", "selftext": "", "permalink": "/r/test/comments/p1/t/"}
    old = {"id": "old", "created_utc": 5, "author": "bob", "title": "old", "selftext": "", "permalink": "/r/test/comments/old/t/"}
    comment = {"id": "k1", "created_utc": 1001, "author": "cat", "body": "hi", "link_id": "t3_old", "parent_id": "t3_old"}
    (tmp_path / "posts.jsonl").write_text(json.dumps(post) + "\n", encoding="utf-8")
    (tmp_path / "comments.jsonl").write_text(json.dumps(comment) + "\n", encoding="utf-8")
    monkeypatch.setattr(fetch, "_get", lambda endpoint, **params: [old])  # the older thread, from the API
    corpus = fetch.read_download(tmp_path / "posts.jsonl", tmp_path / "comments.jsonl")
    assert [(p["post_id"], p["author"], [c["author"] for c in p["comments"]]) for p in corpus] == [
        ("t3_old", "bob", ["cat"]), ("t3_p1", "ann", [])]


def test_fetch_stops_with_an_error_when_a_listing_cannot_move_on(monkeypatch):
    same_second = [{"id": f"p{i}", "created_utc": 1000} for i in range(100)]
    asked = []
    monkeypatch.setattr(fetch, "_get", lambda endpoint, **params: asked.append(params["after"]) or same_second)
    with pytest.raises(RuntimeError, match="stuck"):
        fetch._listing("posts/search", "test", 1000, 2000)
    assert asked == [1000, 1000]  # the second request doesn't start before the window


@pytest.mark.parametrize("name", ["r/pancreaticcancer", "../elsewhere", ""])
def test_a_name_that_would_be_a_path_is_refused(name):
    with pytest.raises(ValueError):
        build.study_dir(name)


def test_a_dry_run_imports_the_corpus_and_calls_no_model(tmp_path, monkeypatch):
    monkeypatch.setenv("PATIENTPUNK_DATA", str(tmp_path))
    monkeypatch.setattr(demographics, "llm_call", lambda *a, **k: pytest.fail("a dry run must not call the model"))
    folder = build.study_dir("Test")
    folder.mkdir(parents=True)
    written = {"author_hash": "a" * 64, "created_utc": "2026-06-01T00:00:00Z"}
    (folder / build.CORPUS).write_text(json.dumps([{
        **written, "post_id": "t3_p1", "title": "Dad", "body": "My dad is 67.", "url": "https://reddit.com/r/test/comments/p1/dad/",
        # a reply to a comment older than the fetched window: its parent isn't in the corpus
        "comments": [{**written, "comment_id": "t1_c1", "parent_id": "t1_gone", "body": "Thank you all."}],
    }]), encoding="utf-8")
    plan = build.build("Test", dry_run=True)
    assert plan["patient_role"]["posts"] == 2
    with closing(open_database(folder / build.DATABASE)) as conn:
        assert conn.execute("SELECT post_id, parent_id, json_extract(metadata, '$.url') FROM posts ORDER BY 1").fetchall() == [
            ("t1_c1", None, "https://reddit.com/r/test/comments/p1/dad/c1/"),
            ("t3_p1", None, "https://reddit.com/r/test/comments/p1/dad/")]
