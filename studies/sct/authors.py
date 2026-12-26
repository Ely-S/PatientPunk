"""One answer per author: who counts, their CDS status, and what they report about each treatment.

The rules are the study plan's; tests/test_sct_study.py has a test for each row of its table.
"""
import sqlite3
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sct_data import PERIODS, minors, usable_items

DRUGS = ("atomoxetine", "lisdexamfetamine", "methylphenidate")
CDS_GROUPS = ("daydreaming", "mental confusion", "low activity")  # the 15 published items
CDS_OVERALL = "cds overall"
HAS, SUSPECTS, NOT = "says they have CDS", "suspects CDS", "says they do not have CDS"  # codebook labels, and author statuses
NOT_STATED = "not stated"
COUNTED = ("improved", "mixed", "worsened", "no change")


@dataclass(frozen=True)
class Effect:
    domain: str
    direction: str            # improved, worsened, no_change, mixed
    attribution: str = "target"
    after_stopping: bool = False
    symptom: str = ""


@dataclass(frozen=True)
class Outcome:
    """What one author reports about one treatment they took."""
    result: str               # one of COUNTED, or why it isn't: see treatment_outcome
    side_effects: bool = False
    verdict: str | None = None  # "helped", "did nothing", "made things worse" or "mixed", naming no symptom
    reported: bool = False      # any effect at all, CDS symptom or not
    unhelped: bool = False      # any such verdict of "did nothing" or "made things worse", for the stricter predictions


@dataclass
class Author:
    user_id: str
    level: str
    status: str = NOT_STATED
    outcomes: dict[str, Outcome] = field(default_factory=dict)            # drug -> outcome; a drug they took is always here
    effects: dict[str, list[Effect]] = field(default_factory=dict)
    effect_period: dict[str, str] = field(default_factory=dict)           # drug -> period of their latest report on it
    sentiment: dict[str, set[str]] = field(default_factory=dict)          # drug -> their overall verdicts on it: positive, negative, mixed
    labels: dict[str, str] = field(default_factory=dict)                  # label -> period of the latest post reporting it
    denies: set[str] = field(default_factory=set)
    post_labels: list[set[str]] = field(default_factory=list)             # labels reported in the same post
    period: str = PERIODS[0]                                              # of their latest item
    active: set[str] = field(default_factory=set)                         # every period they wrote in


def load_codebook(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """({label: group}, {label: meaning}) from the study's codebook."""
    labels = tomllib.loads(path.read_text(encoding="utf-8"))["label"]
    return {l["name"]: l["group"] for l in labels}, {l["name"]: l["means"] for l in labels}


def effect_domains(codebook: Path) -> str:
    """The effects step's --domains-file: every symptom label with its meaning, then the codebook's [[effect]] entries."""
    book = tomllib.loads(codebook.read_text(encoding="utf-8"))
    entries = [l for l in book["label"] if l["group"] in (*CDS_GROUPS, "other symptom")] + book["effect"]
    return "".join(f'{e["name"]} | {" ".join((e.get("as_effect") or e["means"]).split())}\n' for e in entries)


def _symptom_result(directions: set[str]) -> str:
    """One symptom over every report: helping at one time or dose and not at another is mixed."""
    if directions == {"improved"}:
        return "improved"
    if "mixed" in directions or "improved" in directions:
        return "mixed"
    return "worsened" if "worsened" in directions else "no change"


def treatment_outcome(effects: list[Effect], cds: frozenset[str]) -> Outcome:
    """The plan's table. Not counted: "combination only" (improved, but only together with another drug), "after
    stopping only", "not credited" (any other CDS effect the author doesn't credit to this drug) and "no CDS symptom"."""
    on_drug = [e for e in effects if not e.after_stopping]
    target = [e for e in on_drug if e.attribution == "target"]
    side_effects = any(e.domain == "side effect" and e.direction == "worsened" for e in target)
    verdicts = {e.direction for e in target if e.domain == "overall"}
    verdict = (None if not verdicts else {"improved": "helped", "no_change": "did nothing", "worsened": "made things worse",
                                          "mixed": "mixed"}[next(iter(verdicts))] if len(verdicts) == 1 else "mixed")
    by_symptom = defaultdict(set)
    for e in target:
        if e.domain in cds:
            by_symptom[e.domain].add(e.direction)
    results = {_symptom_result(directions) for directions in by_symptom.values()}
    if results:
        if "mixed" in results or {"improved", "worsened"} <= results:
            result = "mixed"
        else:
            result = next(r for r in ("improved", "worsened", "no change") if r in results)
    elif any(e.attribution == "stack" and e.direction == "improved" and e.domain in cds for e in on_drug):
        result = "combination only"
    elif any(e.after_stopping and e.attribution == "target" and e.domain in cds for e in effects):
        result = "after stopping only"
    elif any(e.attribution in ("stack", "unclear") and e.domain in cds for e in effects):
        result = "not credited"
    else:
        result = "no CDS symptom"
    return Outcome(result, side_effects, verdict, any(e.attribution != "other compound" for e in effects),
                   bool(verdicts & {"no_change", "worsened"}))


def cds_status(posts: list[tuple[int, str, dict[str, str]]]) -> str:
    """The latest statement, from (date, post id, {label: stance}). In one post, saying they don't have it comes first,
    and denying having it counts as that only when the post doesn't also suspect it ("not diagnosed, but I think so")."""
    for _, _, labels in sorted(posts, key=lambda p: p[:2], reverse=True):
        for status in (NOT, HAS, SUSPECTS):
            if labels.get(status) == "reports":
                return status
        if labels.get(HAS) == "denies":
            return NOT
    return NOT_STATED


def load_authors(conn: sqlite3.Connection, groups: dict[str, str], cds: frozenset[str] | None = None) -> dict[str, Author]:
    """Every eligible author. Left out: deleted accounts and bots, anyone who ever states an age under 18, and
    anyone who says they don't have CDS. ``cds`` are the effect domains that count as CDS symptoms."""
    cds = cds or cds_domains(groups)
    left_out = minors(conn)
    items = [i for i in usable_items(conn) if i["user_id"] not in left_out]
    by_post = {i["post_id"]: i for i in items}
    authors: dict[str, Author] = {}
    for i in sorted(items, key=lambda i: (i["post_date"], i["post_id"])):
        author = authors.setdefault(i["user_id"], Author(i["user_id"], i["level"]))
        author.period = i["period"]
        author.active.add(i["period"])

    labels = defaultdict(dict)
    for post_id, label, stance in conn.execute("SELECT post_id, label, stance FROM post_labels_latest"):
        if post_id in by_post and label in groups:
            labels[post_id][label] = stance
    statements = defaultdict(list)
    for post_id in sorted(labels, key=lambda p: (by_post[p]["post_date"], p)):
        item, found = by_post[post_id], labels[post_id]
        author = authors[item["user_id"]]
        statements[item["user_id"]].append((item["post_date"], post_id, found))
        reported = {l for l, stance in found.items() if stance == "reports" and groups[l] != "status"}
        author.labels.update(dict.fromkeys(reported, item["period"]))
        author.denies |= {l for l, stance in found.items() if stance == "denies" and groups[l] != "status"}
        if reported:
            author.post_labels.append(reported)
    for user_id, posts in statements.items():
        authors[user_id].status = cds_status(posts)

    newest = ("FROM treatment_reports tr JOIN treatment t ON t.id = tr.drug_id WHERE tr.report_id = (SELECT MAX(x.report_id) "
              "FROM treatment_reports x WHERE x.post_id = tr.post_id AND x.drug_id = tr.drug_id)")
    reports = {}
    for report_id, post_id, drug, sentiment in conn.execute(f"SELECT tr.report_id, tr.post_id, lower(t.canonical_name), tr.sentiment {newest}"):
        if drug in DRUGS and post_id in by_post:
            reports[report_id] = (by_post[post_id], drug)
            if sentiment != "neutral":  # neutral: took it, but doesn't say whether it helped
                authors[by_post[post_id]["user_id"]].sentiment.setdefault(drug, set()).add(sentiment)
    for item, drug in sorted(reports.values(), key=lambda r: (r[0]["post_date"], r[0]["post_id"])):
        author = authors[item["user_id"]]
        author.effects.setdefault(drug, [])
        author.effect_period[drug] = item["period"]
    for report_id, domain, direction, attribution, stopped, symptom in conn.execute(
            "SELECT report_id, domain, direction, attribution, after_stopping, symptom FROM report_effects_latest_all"):
        if report_id in reports:
            item, drug = reports[report_id]
            authors[item["user_id"]].effects[drug].append(Effect(domain, direction, attribution, bool(stopped), symptom or ""))
    for author in authors.values():
        author.outcomes = {drug: treatment_outcome(effects, cds) for drug, effects in author.effects.items()}
    return {u: a for u, a in authors.items() if a.status != NOT}


def cds_domains(groups: dict[str, str], within: tuple[str, ...] = CDS_GROUPS, overall: bool = True, also: tuple[str, ...] = ()) -> frozenset[str]:
    """Effect domains counted as CDS symptoms: the labels in ``within``, "CDS overall", and any named in ``also``."""
    return frozenset([l.lower() for l, g in groups.items() if g in within] + [CDS_OVERALL] * overall + [a.lower() for a in also])
