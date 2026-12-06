"""The trial-recruitment search over a small database in the main pipeline's schema: no network, no API calls."""
import json
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "studies" / "trial_recruitment"))

from patientpunk.db import init_db, register_run  # noqa: E402
from search import Criteria, load_people, search  # noqa: E402


def day(day_of_month: int) -> int:
    return int(datetime(2026, 1, day_of_month, tzinfo=UTC).timestamp())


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
    with closing(init_db(tmp_path / "recruitment.db")) as conn:  # the main schema, as the pipeline builds it
        conn.executemany("INSERT INTO users VALUES (?, 'test', 0)", [(user,) for user in {post[1] for post in POSTS}])
        conn.executemany("INSERT INTO posts (post_id, user_id, post_date, body_text, scraped_at) VALUES (?, ?, ?, ?, 0)",
                         [(post_id, user, day(n), body) for post_id, user, n, body in POSTS])
        register_run(conn, "demographics", {})  # run 1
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
        conn.executemany("INSERT INTO treatment_mentions VALUES (?, ?)", [("p1", 1), ("c1", 2), ("c3", 3)])
        conn.execute("UPDATE posts SET metadata = json_object('url', 'https://reddit.com/r/test/comments/p1/title/')"
                     " WHERE post_id = 'p1'")
        conn.execute("INSERT INTO usernames VALUES ('patient', 'ann_58')")
        yield conn


def found(conn, **criteria) -> list[str]:
    return sorted(person.person_id for person in search(conn, load_people(conn), Criteria(**criteria)).people)


# ── Who each person is ───────────────────────────────────────────────────────

def test_a_patient_is_described_by_their_own_profile(conn):
    patient = {person.person_id: person for person in load_people(conn)}["patient"]
    assert (patient.role, patient.age, patient.sex, patient.location) == ("patient", 58, "female", "United States / Texas")
    facts = {(fact.field, fact.value): fact for fact in patient.facts}
    assert facts[("condition", "pancreatic cancer")].detail == "severe"
    assert facts[("treatment", "gemcitabine")].detail == "reported: positive"  # their own use outranks the mention
    assert facts[("age", "58")].quote == "I'm 58F"
    assert (patient.url, patient.username) == ("https://reddit.com/r/test/comments/p1/title/", "ann_58")


def test_a_carer_is_described_by_their_patient_not_themselves(conn):
    carer = {person.person_id: person for person in load_people(conn)}["carer"]
    # Most of their posts are about their father, so the post about their mother is left out.
    assert (carer.role, carer.relation, carer.age, carer.sex, carer.deceased) == ("carer", "father", 67, "male", False)
    assert {(fact.field, fact.value, fact.detail) for fact in carer.facts if fact.field in ("condition", "treatment")} == {
        ("condition", "pancreatic cancer", None), ("treatment", "folfirinox", "mentioned")}


# ── Searching ────────────────────────────────────────────────────────────────

def test_a_search_counts_who_is_left_after_each_criterion(conn):
    result = search(conn, load_people(conn), Criteria(age_min=50, conditions=["pancreatic cancer"]))
    assert result.funnel == [
        ("All authors", 4), ("Role: carer or patient", 3), ("Patient not reported to have died", 2),
        ("Author not under 18", 2), ("Age 50 to 200", 2), ("Condition: pancreatic cancer", 2)]
    assert result.matched == 2 and result.breakdowns["Role"] == {"patient": 1, "carer": 1}


def test_the_funnel_says_whether_terms_combine_with_and_or_or(conn):
    criteria = Criteria(conditions=["cancer", "PDAC"], any_condition=True, exclude_treatments=["metformin", "aspirin"])
    assert [label for label, _ in search(conn, load_people(conn), criteria).funnel[-2:]] == [
        "Condition: cancer OR PDAC", "Treatment NOT: metformin OR aspirin"]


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


def test_conditions_match_whole_words_or_their_canonical_name_and_treatments_their_name(conn):
    assert found(conn, conditions=["cancer"]) == ["carer", "patient"]
    assert found(conn, conditions=["pancrea"]) == []  # whole words only, as the pipeline's condition filter
    assert found(conn, conditions=["PDAC"]) == ["carer", "patient"]  # its canonical name, pancreatic cancer
    assert found(conn, conditions=["pancreatic"], severities=["severe"]) == ["patient"]  # the carer's has no severity
    assert found(conn, conditions=["pancreatic"], severities=["severe"], include_unknown=True) == ["carer", "patient"]
    assert found(conn, conditions=["pancreatic cancer", "diabetes"]) == []         # the mother's diabetes isn't the father's
    assert found(conn, treatments=["Gemcitabine", "folfirinox"]) == ["carer", "patient"]
    assert found(conn, treatments=["gem"]) == []  # a treatment is named in full, as stored
    assert found(conn, treatments=["gemcitabine", "folfirinox"], any_treatment=False) == []
    assert found(conn, treatments=["folfirinox"], reported_use_only=True) == []
    assert found(conn, treatments=["metformin"]) == []  # named only in the post about the carer's mother
    assert found(conn, exclude_conditions=["PDAC"]) == []
    assert found(conn, exclude_treatments=["Folfirinox"]) == ["patient"]
    assert found(conn, exclude_treatments=["folfirinox"], reported_use_only=True) == ["patient"]  # named is enough


def test_an_activity_window_counts_back_from_the_newest_post(conn):
    everyone = {"roles": {"patient", "carer", "unclear"}, "include_deceased": True}
    assert found(conn, active_within_days=2, **everyone) == ["carer", "lurker", "widow"]
    assert found(conn, active_within_days=0, **everyone) == ["lurker"]  # the newest day only, not no filter


def test_a_keyword_finds_posts_and_shows_the_words_around_it(conn):
    result = search(conn, load_people(conn), Criteria(keywords=["stage iv ", " "]))  # a blank term would match everyone
    [person] = result.people
    [hit] = [fact for fact in person.facts if fact.field == "keyword"]
    assert person.person_id == "patient" and "Stage IV" in hit.quote


def test_the_command_line_takes_every_criterion(conn, tmp_path, monkeypatch, capsys):
    import run_recruitment

    conn.commit()  # the command line reads the database through its own connection
    db_path, out = tmp_path / "recruitment.db", tmp_path / "result.json"

    def run(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["run_recruitment.py", "--db", str(db_path), *args])
        run_recruitment.main()

    run("--role", "carer", "--condition", "pancreatic cancer", "--severity", "severe", "--include-unknown",
        "--treatment", "folfirinox", "--include-deceased", "--json", str(out))
    assert [person["person_id"] for person in json.loads(out.read_text(encoding="utf-8"))["people"]] == ["carer"]
    assert "| Role: carer | 2 |" in capsys.readouterr().out  # the widow too
    for args in (["--treatment", "gemcitabine", "--treatment", "folfirinox", "--all-treatments"],
                 ["--treatment", "folfirinox", "--reported-only"],
                 ["--exclude-condition", "pancreatic cancer"]):  # each finds nobody, as in the condition and treatment test
        run(*args, "--json", str(out))
        assert json.loads(out.read_text(encoding="utf-8"))["people"] == [], args
    with pytest.raises(SystemExit):
        run("--role", "doctor")


def test_the_invitation_link_opens_a_filled_in_message():
    from urllib.parse import parse_qs, urlsplit

    import invitation
    subject, message = invitation.split(invitation.template())
    assert subject and message  # whatever the wording, the file has a subject line and a message
    link = urlsplit(invitation.compose_link("ann_58", "For {username}: a trial & you", "Hi u/{username}, 50% off? No."))
    assert (link.netloc, link.path) == ("www.reddit.com", "/message/compose/")
    assert parse_qs(link.query) == {"to": ["ann_58"], "subject": ["For ann_58: a trial & you"],
                                    "message": ["Hi u/ann_58, 50% off? No."]}


def test_an_opt_out_outranks_a_message_and_names_ignore_case(tmp_path):
    import sqlite3

    import contacts
    path = tmp_path / "contacts.db"
    assert contacts.statuses(path) == {}
    contacts.record(path, "Ann_58", contacts.OPTED_OUT)
    contacts.record(path, "ann_58", contacts.MESSAGED)
    contacts.record(path, "bob", contacts.MESSAGED)
    assert {name: status for name, (status, _) in contacts.statuses(path).items()} == {
        "ann_58": "opted out", "bob": "messaged"}
    with pytest.raises(sqlite3.IntegrityError):
        contacts.record(path, "cy", "maybe later")
    assert contacts.is_record(path)


def test_only_a_contact_record_or_an_empty_file_is_taken_for_one(conn, tmp_path):
    import contacts
    new = tmp_path / "new.db"
    new.write_bytes(b"")  # as the README's command creates it
    assert contacts.is_record(new)
    assert not contacts.is_record(tmp_path / "recruitment.db")  # the recruitment database, given by mistake
    (tmp_path / "contacts.csv").write_text("time,username,status\n", encoding="utf-8")
    assert not contacts.is_record(tmp_path / "contacts.csv")
