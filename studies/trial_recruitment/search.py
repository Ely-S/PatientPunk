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
from typing import Literal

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
    any_condition: bool = False       # one of the conditions is enough, instead of all
    severities: set[Literal[SEVERITIES]] = set()
    treatments: list[str] = []        # canonical treatment names, as stored (any case)
    any_treatment: bool = True
    reported_use_only: bool = False   # leave out treatments the person's posts only name
    keywords: list[str] = []          # any of these phrases, in any of the person's posts
    active_within_days: int | None = Field(None, ge=0)  # counted back from the newest post in the database
    include_unknown: bool = False     # keep people whose age, sex or place isn't known when filtering on it
    include_deceased: bool = False
    include_minor_authors: bool = False

    @field_validator("conditions", "treatments", "keywords")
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
        return ", ".join(f.value for f in self.facts if f.field == kind)


class Result(BaseModel):
    matched: int
    funnel: list[tuple[str, int]]          # the people left after each criterion, from every author down
    breakdowns: dict[str, dict[str, int]]  # the matched people by role, sex, age decade and country
    people: list[Person]                   # the matches, most recently active first


_URL = "json_extract(p.metadata, '$.url')"
_TEXT = "COALESCE(p.title, '') || ' ' || p.body_text"
# Each query gives (user_id, [post_id,] field, value, detail, quote, url), oldest post first.
_OWN = f"""
    SELECT p.user_id, c.field, c.value, NULL, c.evidence, {_URL}, p.post_date
    FROM demographic_claims_latest c JOIN posts p ON p.post_id = c.post_id
    UNION ALL
    SELECT o.user_id, 'condition', o.condition_name, l.severity, o.evidence, {_URL}, o.post_date
    FROM condition_observations o JOIN conditions_latest l USING (user_id, condition_name)
    JOIN posts p ON p.post_id = o.post_id
    UNION ALL
    SELECT p.user_id, 'treatment', t.canonical_name, 'reported: ' || r.sentiment, NULL, {_URL}, p.post_date
    FROM treatment_reports r JOIN posts p ON p.post_id = r.post_id JOIN treatment t ON t.id = r.drug_id
    WHERE r.report_id = (  -- each post's latest report, as report_doses_latest reads it
        SELECT MAX(r2.report_id) FROM treatment_reports r2 WHERE r2.post_id = r.post_id AND r2.drug_id = r.drug_id)
    ORDER BY 7"""
_MENTIONS = f"""
    SELECT p.user_id, m.post_id, 'treatment', t.canonical_name, 'mentioned', NULL, {_URL}
    FROM treatment_mentions m JOIN posts p ON p.post_id = m.post_id JOIN treatment t ON t.id = m.drug_id
    ORDER BY p.post_date"""
_PATIENT = f"""
    SELECT p.user_id, c.post_id, c.field, c.value, NULL, c.evidence, {_URL}, p.post_date
    FROM patient_claims c JOIN posts p ON p.post_id = c.post_id ORDER BY p.post_date"""


def _patient(claims: list[tuple]) -> tuple[str, list[tuple]]:
    """(role, the claims that describe the patient) from an author's patient_claims rows, oldest
    first. The role is the one most of their posts state, the newest on a tie. A carer's patient is
    the relation most of their posts name; posts that name another are left out, so a mother's age
    is never paired with a father's illness. A post that names no relation ("he passed last week")
    is taken to be about the same patient."""
    def most(name: str, rows: list[tuple]) -> str | None:
        values = [value for _, field, value, *_ in rows if field == name]
        return max(reversed(values), key=Counter(values).get, default=None)

    role = most("role", claims) or "unclear"
    if role != "carer":
        return role, [c for c in claims if c[1:3] == ("role", role)]
    as_carer = {c[0] for c in claims if c[1:3] == ("role", "carer")}
    claims = [c for c in claims if c[0] in as_carer]
    relation = most("relation", claims)
    about_others = {c[0] for c in claims if c[1] == "relation" and c[2] != relation}
    return role, [c for c in claims if c[0] not in about_others]


def load_people(conn: sqlite3.Connection) -> list[Person]:
    """One Person per author, with the newest fact for each field, condition and treatment."""
    def by_user(sql: str) -> dict[str, list[tuple]]:
        rows = defaultdict(list)
        for user, *row in conn.execute(sql):
            rows[user].append(tuple(row))
        return rows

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
        rows = [row[1:] for row in mentions[user]] + own[user]
        if role == "carer":  # the author's own age, sex, conditions and use aren't the patient's
            others = {c[0] for c in patient_claims[user]} - {c[0] for c in about}  # posts about someone else
            rows = ([row[1:] for row in mentions[user] if row[0] not in others]
                    + [row for row in own[user] if row[0] in ("country", "state", "city")])
            # Resolved as an author's own are (resolve_demographics): the age advanced to their newest post.
            profile, _ = _resolve([(c[6], c[0], c[1], c[2]) for c in about if c[1] in ("age", "sex")], last_post)
            resolved = dict(zip(PROFILE_FIELDS, profile))
            age, sex = resolved["age"], resolved["sex"]
        facts = {(name, value if name in ("condition", "treatment") else ""):
                 Fact(field=name, value=value, detail=detail, quote=quote, url=link)
                 for name, value, detail, quote, link, *_ in rows + [claim[1:] for claim in about]}
        people.append(Person(
            person_id=user, username=username, role=role,
            relation=facts[("relation", "")].value if ("relation", "") in facts else None,
            age=age, sex=sex, location=location, city=city, deceased=("deceased", "") in facts,
            minor_author=bool(minor), posts=posts, url=url, facts=list(facts.values()),
            last_active=datetime.fromtimestamp(last_post, UTC).date() if last_post else None))
    return people


def search(conn: sqlite3.Connection, people: list[Person], criteria: Criteria) -> Result:
    c = criteria
    country, state = canonical_place("country", c.country).casefold(), canonical_place("state", c.state).casefold()
    newest = max((p.last_active for p in people if p.last_active), default=date.min)
    low, high = c.age_min or 0, c.age_max if c.age_max is not None else 200

    def known(value, ok) -> bool:
        return c.include_unknown if value in (None, "") else ok(value)

    def in_place(p: Person) -> bool:
        own_country, _, own_state = (p.location or "").casefold().partition(" / ")
        return ((not country or known(own_country, lambda own: own == country))
                and (not state or known(own_state, lambda own: own == state))
                and (not c.city or known(p.city, lambda own: c.city.casefold() in own.casefold())))

    def has_conditions(p: Person) -> bool:
        names = [f.value for f in p.facts if f.field == "condition" and f.detail != "resolved"
                 and (not c.severities or f.detail in c.severities or (f.detail is None and c.include_unknown))]
        if not c.conditions:
            return bool(names)
        need = any if c.any_condition else all
        return need(any(condition_matches(name, term) for name in names) for term in c.conditions)

    def has_treatments(p: Person) -> bool:
        names = {f.value.casefold() for f in p.facts if f.field == "treatment"
                 and not (c.reported_use_only and f.detail == "mentioned")}
        return (any if c.any_treatment else all)(term.casefold() in names for term in c.treatments)

    from utilities.db import post_text  # here, not at the top: utilities reads the LLM settings on import

    conn.create_function("casefold", 1, str.casefold, deterministic=True)  # SQLite's lower() folds ASCII only
    found = defaultdict(list)  # each person's posts holding a keyword, with the words around it
    for keyword in c.keywords:
        for user, title, body, parent, url in conn.execute(
                f"SELECT p.user_id, p.title, p.body_text, p.parent_id, {_URL} FROM posts p "
                f"WHERE instr(casefold({_TEXT}), ?)", (keyword.casefold(),)):
            text = post_text(title, body, parent)
            hit = re.search(re.escape(keyword), text, re.IGNORECASE)  # none only where casefold matched (ß, ss)
            at, end = (hit.start(), hit.end()) if hit else (0, 0)
            found[user].append(Fact(field="keyword", value=keyword, url=url,
                                    quote=text[max(0, at - 80):end + 80].strip()))

    steps = [
        (True, f"Role: {' or '.join(sorted(c.roles))}", lambda p: p.role in c.roles),
        (not c.include_deceased, "Patient not reported to have died", lambda p: not p.deceased),
        (not c.include_minor_authors, "Author not under 18", lambda p: not p.minor_author),
        (c.active_within_days is not None, f"Posted in the last {c.active_within_days} days of the data",
         lambda p: p.last_active and (newest - p.last_active).days <= c.active_within_days),
        (c.age_min is not None or c.age_max is not None, f"Age {low:g} to {high:g}",
         lambda p: known(p.age, lambda age: low <= age <= high)),
        (c.sexes, f"Sex: {' or '.join(sorted(c.sexes))}", lambda p: known(p.sex, lambda sex: sex in c.sexes)),
        (country or state or c.city, f"Lives in {', '.join(filter(None, (c.city, c.state, c.country)))}", in_place),
        (c.conditions or c.severities, f"Condition: {', '.join([*c.conditions, *sorted(c.severities)])}", has_conditions),
        (c.treatments, f"Treatment tried: {', '.join(c.treatments)}", has_treatments),
        (c.keywords, f"Posts say: {', '.join(c.keywords)}", lambda p: p.person_id in found),
    ]
    funnel = [("All authors", len(people))]
    for active, label, keep in steps:
        if active:
            people = [p for p in people if keep(p)]
            funnel.append((label, len(people)))
    people = sorted(people, key=lambda p: p.last_active or date.min, reverse=True)
    return Result(
        matched=len(people), funnel=funnel,
        breakdowns={
            "Role": Counter(p.role for p in people),
            "Sex": Counter(p.sex or "unknown" for p in people),
            "Age": Counter("unknown" if p.age is None else f"{int(p.age // 10 * 10)}s" for p in people),
            "Country": Counter((p.location or "unknown").partition(" / ")[0] for p in people),
        },
        people=[p.model_copy(update={"facts": p.facts + found[p.person_id]}) for p in people])
