"""Search a recruitment database for the people who match a trial's eligibility criteria.

load_people resolves one Person per author from what the pipeline read, and search filters them,
counting who is left after each criterion. A person describes the patient: the author's own
details for a patient, and what the author's posts say about the person they care for otherwise.
Place is always the author's.
"""
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from typing import Literal, NamedTuple

from patientpunk.conditions import condition_matches
from patientpunk.db import PROFILE_FIELDS
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from import_posts import DELETED_USER_ID
from resolve_demographics import _resolve, canonical_place

ROLES = ("patient", "carer", "unclear")
SEXES = ("female", "male", "non-binary")  # as resolve_demographics.normalize_sex gives them
SEVERITIES = ("mild", "moderate", "severe")  # as the demographics prompt asks for them
Role = Literal[ROLES]


class Criteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: set[Role] = {"patient", "carer"}
    age_min: float | None = Field(None, ge=0, allow_inf_nan=False)
    age_max: float | None = Field(None, ge=0, allow_inf_nan=False)
    sexes: set[Literal[SEXES]] = set()
    country: str = ""
    state: str = ""
    city: str = ""
    conditions: list[str] = []        # whole words of a name, or of its canonical name, as the pipeline's filter (#239)
    any_condition: bool = False       # one of the conditions is enough (OR), instead of all (AND)
    exclude_conditions: list[str] = []  # leave out anyone who has stated one of these, even as resolved
    severities: set[Literal[SEVERITIES]] = set()
    treatments: list[str] = []        # canonical treatment names, as stored (any case)
    any_treatment: bool = True        # one of the treatments is enough (OR), instead of all (AND)
    exclude_treatments: list[str] = []  # leave out anyone whose posts name one of these
    reported_use_only: bool = False   # leave out treatments the person's posts only name
    keywords: list[str] = []          # any of these phrases, in any of the person's posts
    active_within_days: int | None = Field(None, ge=0)  # counted back from the newest post in the database
    include_unknown: bool = False     # keep people whose age, sex or place isn't known when filtering on it
    include_deceased: bool = False
    include_minor_authors: bool = False

    @field_validator("conditions", "exclude_conditions", "treatments", "exclude_treatments", "keywords")
    @classmethod
    def _no_blank_terms(cls, terms: list[str]) -> list[str]:
        return [term.strip() for term in terms if term.strip()]  # "" would match every post and name

    @model_validator(mode="after")
    def _ages_in_order(self) -> "Criteria":
        if self.age_min is not None and self.age_max is not None and self.age_min > self.age_max:
            raise ValueError(f"age_min {self.age_min:g} is above age_max {self.age_max:g}")  # would match nobody
        return self


class Fact(BaseModel):
    """One thing known about a person's patient, with the words it came from and where to read them."""

    field: str                 # role, relation, deceased, age, sex, country, state, city, condition, treatment or keyword
    value: str
    detail: str | None = None  # a condition's severity; a treatment's "reported: <sentiment>" (the author's own use) or "mentioned"
    quote: str | None = None
    url: str | None = None


class Person(BaseModel):
    person_id: str             # the author's hashed username
    username: str | None       # the author's Reddit username, to contact them; None unless the corpus kept it
    role: Role
    relation: str | None       # a carer's patient: father, wife, friend
    age: float | None
    sex: str | None
    location: str | None       # the author's "country / state"
    city: str | None
    deceased: bool             # a post says the carer's patient has died
    minor_author: bool
    posts: int
    last_active: date | None
    url: str | None            # the author's newest post, where they can be reached
    facts: list[Fact]

    @property
    def label(self) -> str:
        """The Reddit username, or the start of the hashed id when the corpus kept none."""
        return self.username or f"#{self.person_id[:10]}"

    def named(self, kind: str) -> str:
        """The person's conditions or treatments, joined."""
        return ", ".join(fact.value for fact in self.facts if fact.field == kind)


class Result(BaseModel):
    matched: int
    funnel: list[tuple[str, int]]          # the people left after each criterion, from every author down
    breakdowns: dict[str, dict[str, int]]  # the matched people by role, sex, age decade and country
    people: list[Person]                   # the matches, most recently active first


_URL = "json_extract(p.metadata, '$.url')"
_TEXT = "COALESCE(p.title, '') || ' ' || p.body_text"


class Claim(NamedTuple):
    """One thing a post states, as each query below gives it after the author's user_id, oldest post first."""

    post_id: str
    field: str             # age, sex, country, state, city, role, relation, deceased, condition or treatment
    value: str
    detail: str | None     # a condition's severity; a treatment's "reported: <sentiment>" or "mentioned"
    quote: str | None
    url: str | None
    post_date: int | None


_OWN = f"""
    SELECT p.user_id, c.post_id, c.field, c.value, NULL, c.evidence, {_URL}, p.post_date
    FROM demographic_claims_latest c JOIN posts p ON p.post_id = c.post_id
    UNION ALL
    SELECT o.user_id, o.post_id, 'condition', o.condition_name, l.severity, o.evidence, {_URL}, o.post_date
    FROM condition_observations o JOIN conditions_latest l USING (user_id, condition_name)
    JOIN posts p ON p.post_id = o.post_id
    UNION ALL
    SELECT p.user_id, r.post_id, 'treatment', t.canonical_name, 'reported: ' || r.sentiment, NULL, {_URL}, p.post_date
    FROM treatment_reports r JOIN posts p ON p.post_id = r.post_id JOIN treatment t ON t.id = r.drug_id
    WHERE r.report_id = (  -- each post's latest report, as report_doses_latest reads it
        SELECT MAX(r2.report_id) FROM treatment_reports r2 WHERE r2.post_id = r.post_id AND r2.drug_id = r.drug_id)
    ORDER BY post_date"""
_MENTIONS = f"""
    SELECT p.user_id, m.post_id, 'treatment', t.canonical_name, 'mentioned', NULL, {_URL}, p.post_date
    FROM treatment_mentions m JOIN posts p ON p.post_id = m.post_id JOIN treatment t ON t.id = m.drug_id
    ORDER BY p.post_date"""
_PATIENT = f"""
    SELECT p.user_id, c.post_id, c.field, c.value, NULL, c.evidence, {_URL}, p.post_date
    FROM patient_claims c JOIN posts p ON p.post_id = c.post_id ORDER BY p.post_date"""


def _patient(claims: list[Claim]) -> tuple[str, list[Claim]]:
    """(role, the claims that describe the patient) from an author's patient_claims, oldest first. The
    role is the one most of their posts state, the newest on a tie. A carer's patient is the relation
    most of their posts name; posts that name another are left out, so a mother's age is never paired
    with a father's illness. A post that names no relation ("he passed last week") is taken to be about
    the same patient."""
    def most(field: str, claims: list[Claim]) -> str | None:
        values = [claim.value for claim in claims if claim.field == field]
        return max(reversed(values), key=Counter(values).get, default=None)

    role = most("role", claims) or "unclear"
    if role != "carer":
        return role, [claim for claim in claims if (claim.field, claim.value) == ("role", role)]
    as_carer = {claim.post_id for claim in claims if (claim.field, claim.value) == ("role", "carer")}
    claims = [claim for claim in claims if claim.post_id in as_carer]
    relation = most("relation", claims)
    about_others = {claim.post_id for claim in claims if claim.field == "relation" and claim.value != relation}
    return role, [claim for claim in claims if claim.post_id not in about_others]


def load_people(conn: sqlite3.Connection) -> list[Person]:
    """One Person per author, with the newest fact for each field, condition and treatment."""
    def by_user(sql: str) -> dict[str, list[Claim]]:
        claims = defaultdict(list)
        for user, *row in conn.execute(sql):
            claims[user].append(Claim(*row))
        return claims

    own, mentions, patient_claims = by_user(_OWN), by_user(_MENTIONS), by_user(_PATIENT)
    profiles = {user: profile for user, *profile in conn.execute(
        "SELECT user_id, age, sex, location, city, ever_minor FROM user_profiles_latest")}
    people = []
    for user, posts, last_post, url, username in conn.execute(
            f"SELECT p.user_id, COUNT(*), MAX(p.post_date), {_URL}, u.username"
            " FROM posts p LEFT JOIN usernames u USING (user_id) WHERE p.user_id != ? GROUP BY p.user_id",
            (DELETED_USER_ID,)):
        role, about = _patient(patient_claims[user])
        age, sex, location, city, minor = profiles.get(user, (None,) * 5)
        stated = mentions[user] + own[user]  # later claims win: the author's reported use over a mention
        if role == "carer":  # the author's own age, sex, conditions and use aren't the patient's
            posts_about_others = {claim.post_id for claim in patient_claims[user]} - {claim.post_id for claim in about}
            stated = ([mention for mention in mentions[user] if mention.post_id not in posts_about_others]
                      + [claim for claim in own[user] if claim.field in ("country", "state", "city")])
            # Resolved as an author's own are (resolve_demographics): the age advanced to their newest post.
            profile, _ = _resolve([(claim.post_date, claim.post_id, claim.field, claim.value)
                                   for claim in about if claim.field in ("age", "sex")], last_post)
            resolved = dict(zip(PROFILE_FIELDS, profile))
            age, sex = resolved["age"], resolved["sex"]
        facts = {(claim.field, claim.value if claim.field in ("condition", "treatment") else ""):
                 Fact(field=claim.field, value=claim.value, detail=claim.detail, quote=claim.quote, url=claim.url)
                 for claim in stated + about}
        people.append(Person(
            person_id=user, username=username, role=role,
            relation=facts[("relation", "")].value if ("relation", "") in facts else None,
            age=age, sex=sex, location=location, city=city, deceased=("deceased", "") in facts,
            minor_author=bool(minor), posts=posts, url=url, facts=list(facts.values()),
            last_active=datetime.fromtimestamp(last_post, UTC).date() if last_post else None))
    return people


def search(conn: sqlite3.Connection, people: list[Person], criteria: Criteria) -> Result:
    country = canonical_place("country", criteria.country).casefold()
    state = canonical_place("state", criteria.state).casefold()
    newest = max((person.last_active for person in people if person.last_active), default=date.min)
    low = criteria.age_min or 0
    high = criteria.age_max if criteria.age_max is not None else 200

    def known(value, matches) -> bool:
        return criteria.include_unknown if value in (None, "") else matches(value)

    def in_place(person: Person) -> bool:
        own_country, _, own_state = (person.location or "").casefold().partition(" / ")
        city = criteria.city.casefold()
        return ((not country or known(own_country, lambda own: own == country))
                and (not state or known(own_state, lambda own: own == state))
                and (not city or known(person.city, lambda own: city in own.casefold())))

    def has_conditions(person: Person) -> bool:
        names = [fact.value for fact in person.facts if fact.field == "condition" and fact.detail != "resolved"
                 and (not criteria.severities or fact.detail in criteria.severities
                      or (fact.detail is None and criteria.include_unknown))]
        if not criteria.conditions:
            return bool(names)
        need = any if criteria.any_condition else all
        return need(any(condition_matches(name, term) for name in names) for term in criteria.conditions)

    def has_excluded_condition(person: Person) -> bool:
        names = [fact.value for fact in person.facts if fact.field == "condition"]
        return any(condition_matches(name, term) for name in names for term in criteria.exclude_conditions)

    def has_treatments(person: Person) -> bool:
        names = {fact.value.casefold() for fact in person.facts if fact.field == "treatment"
                 and not (criteria.reported_use_only and fact.detail == "mentioned")}
        need = any if criteria.any_treatment else all
        return need(term.casefold() in names for term in criteria.treatments)

    def has_excluded_treatment(person: Person) -> bool:  # named is enough, even with reported_use_only
        names = {fact.value.casefold() for fact in person.facts if fact.field == "treatment"}
        return any(term.casefold() in names for term in criteria.exclude_treatments)

    from utilities.db import post_text  # here, not at the top: utilities reads the LLM settings on import

    conn.create_function("casefold", 1, str.casefold, deterministic=True)  # SQLite's lower() folds ASCII only
    found = defaultdict(list)  # each person's posts holding a keyword, with the words around it
    for keyword in criteria.keywords:
        for user, title, body, parent, url in conn.execute(
                f"SELECT p.user_id, p.title, p.body_text, p.parent_id, {_URL} FROM posts p "
                f"WHERE instr(casefold({_TEXT}), ?)", (keyword.casefold(),)):
            text = post_text(title, body, parent)
            match = re.search(re.escape(keyword), text, re.IGNORECASE)  # none only where casefold matched (ß, ss)
            start, end = (match.start(), match.end()) if match else (0, 0)
            found[user].append(Fact(field="keyword", value=keyword, url=url,
                                    quote=text[max(0, start - 80):end + 80].strip()))

    places = ", ".join(filter(None, (criteria.city, criteria.state, criteria.country)))
    conditions = (" OR " if criteria.any_condition else " AND ").join(criteria.conditions)
    severity = f" (severity {' or '.join(sorted(criteria.severities))})" if criteria.severities else ""
    steps = [  # (whether the criterion is in use, its funnel label, the test a person must pass)
        (True, f"Role: {' or '.join(sorted(criteria.roles))}", lambda person: person.role in criteria.roles),
        (not criteria.include_deceased, "Patient not reported to have died", lambda person: not person.deceased),
        (not criteria.include_minor_authors, "Author not under 18", lambda person: not person.minor_author),
        (criteria.active_within_days is not None, f"Posted in the last {criteria.active_within_days} days of the data",
         lambda person: person.last_active and (newest - person.last_active).days <= criteria.active_within_days),
        (criteria.age_min is not None or criteria.age_max is not None, f"Age {low:g} to {high:g}",
         lambda person: known(person.age, lambda age: low <= age <= high)),
        (criteria.sexes, f"Sex: {' or '.join(sorted(criteria.sexes))}",
         lambda person: known(person.sex, lambda sex: sex in criteria.sexes)),
        (country or state or criteria.city, f"Lives in {places}", in_place),
        (criteria.conditions or criteria.severities, f"Condition: {conditions or 'any'}{severity}", has_conditions),
        (criteria.exclude_conditions, f"Condition NOT: {' OR '.join(criteria.exclude_conditions)}",
         lambda person: not has_excluded_condition(person)),
        (criteria.treatments, f"Treatment tried: {(' OR ' if criteria.any_treatment else ' AND ').join(criteria.treatments)}",
         has_treatments),
        (criteria.exclude_treatments, f"Treatment NOT: {' OR '.join(criteria.exclude_treatments)}",
         lambda person: not has_excluded_treatment(person)),
        (criteria.keywords, f"Posts say: {', '.join(criteria.keywords)}", lambda person: person.person_id in found),
    ]
    funnel = [("All authors", len(people))]
    for in_use, label, passes in steps:
        if in_use:
            people = [person for person in people if passes(person)]
            funnel.append((label, len(people)))
    people = sorted(people, key=lambda person: person.last_active or date.min, reverse=True)
    return Result(
        matched=len(people), funnel=funnel,
        breakdowns={
            "Role": Counter(person.role for person in people),
            "Sex": Counter(person.sex or "unknown" for person in people),
            "Age": Counter("unknown" if person.age is None else f"{int(person.age // 10 * 10)}s" for person in people),
            "Country": Counter((person.location or "unknown").partition(" / ")[0] for person in people),
        },
        people=[person.model_copy(update={"facts": person.facts + found[person.person_id]}) for person in people])
