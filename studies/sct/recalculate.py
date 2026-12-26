"""Second, independent calculation of the study's published figures, to catch errors in the main one.

Written from PLAN.md alone, without reading the main analysis; keep it that way.

    uv run python studies/sct/recalculate.py --db DB --codebook CODEBOOK.toml --out recalculated.json
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

from scipy.stats import binomtest

DRUGS = ("atomoxetine", "lisdexamfetamine", "methylphenidate")
CDS_GROUPS = ("daydreaming", "mental confusion", "low activity")
HAS, SUSPECTS, HAS_NOT = "says they have CDS", "suspects CDS", "says they do not have CDS"
NOT_STATED = "not stated"
COUNTED = ("improved", "mixed", "worsened", "no change")
UNCOUNTED = ("improved only on a combination", "only got worse after stopping",
             "verdict naming no symptom", "other effects only", "no effect reported")

# A comment's text is its body; a top-level post's is its title or body. {c} is the column.
_KEPT = "lower(trim(coalesce({c}, ''), char(32, 9, 10, 13))) NOT IN ('', '[removed]', '[deleted]')"
SETUP = f"""
CREATE TEMP TABLE item AS
    SELECT post_id, user_id, post_date FROM posts
    WHERE user_id != 'deleted'
      AND ({_KEPT.format(c='body_text')} OR (parent_id IS NULL AND {_KEPT.format(c='title')}));

-- Each author's latest item that says anything about their status. Undated items come first. Within
-- one item: a plain "do not have" beats "have", which beats "suspect", which beats denying "have".
CREATE TEMP TABLE author_status AS
    SELECT user_id, status FROM (
        SELECT i.user_id, s.status, ROW_NUMBER() OVER (
            PARTITION BY i.user_id ORDER BY i.post_date IS NULL, i.post_date DESC, i.post_id DESC, s.strength) AS n
        FROM item i JOIN (
            SELECT post_id, label AS status,
                   CASE label WHEN '{HAS_NOT}' THEN 1 WHEN '{HAS}' THEN 2 ELSE 3 END AS strength
            FROM post_labels_latest
            WHERE stance = 'reports' AND label IN ('{HAS_NOT}', '{HAS}', '{SUSPECTS}')
            UNION ALL
            SELECT post_id, '{HAS_NOT}', 4 FROM post_labels_latest WHERE stance = 'denies' AND label = '{HAS}'
        ) s ON s.post_id = i.post_id
    ) WHERE n = 1;

CREATE TEMP TABLE author AS
    SELECT u.user_id, coalesce(s.status, '{NOT_STATED}') AS status,
           EXISTS (SELECT 1 FROM user_profiles_latest p WHERE p.user_id = u.user_id AND p.ever_minor = 1)
           OR EXISTS (SELECT 1 FROM item x WHERE x.user_id = u.user_id
                      AND x.post_id NOT IN (SELECT post_id FROM demographics_post_runs)) AS minor  -- an unread item may state an age
    FROM (SELECT DISTINCT user_id FROM item) u LEFT JOIN author_status s ON s.user_id = u.user_id;
CREATE TEMP TABLE eligible AS
    SELECT user_id, status FROM author WHERE NOT minor AND status != '{HAS_NOT}';

CREATE TEMP TABLE took AS
    SELECT DISTINCT lower(t.canonical_name) AS drug, i.user_id
    FROM treatment_reports r JOIN treatment t ON t.id = r.drug_id
    JOIN item i ON i.post_id = r.post_id JOIN eligible e ON e.user_id = i.user_id;
CREATE TEMP TABLE effect AS
    SELECT lower(t.canonical_name) AS drug, i.user_id, lower(f.domain) AS domain, f.direction, f.attribution,
           coalesce(f.after_stopping, 0) AS after_stopping,
           lower(f.domain) IN (SELECT name FROM cds_symptom) AS cds
    FROM report_effects_latest_all f JOIN treatment_reports r ON r.report_id = f.report_id
    JOIN treatment t ON t.id = r.drug_id
    JOIN item i ON i.post_id = r.post_id JOIN eligible e ON e.user_id = i.user_id;

-- The effects the main result uses: a CDS symptom, credited to the drug, while taking it.
CREATE TEMP TABLE main_effect AS
    SELECT drug, user_id, domain, max(direction = 'improved') AS improved, max(direction = 'worsened') AS worsened,
           max(direction = 'no_change') AS no_change, max(direction = 'mixed') AS mixed
    FROM effect WHERE cds AND attribution = 'target' AND NOT after_stopping GROUP BY drug, user_id, domain;

CREATE TEMP TABLE outcome AS
    SELECT k.drug, k.user_id,
        CASE
            WHEN m.user_id IS NOT NULL THEN CASE
                WHEN m.mixed OR (m.improved AND m.worsened) THEN 'mixed'
                WHEN m.improved THEN 'improved'
                WHEN m.worsened THEN 'worsened'
                ELSE 'no change' END
            WHEN x.stack THEN '{UNCOUNTED[0]}'
            WHEN x.stopped THEN '{UNCOUNTED[1]}'
            WHEN x.verdict THEN '{UNCOUNTED[2]}'
            WHEN x.user_id IS NOT NULL THEN '{UNCOUNTED[3]}'
            ELSE '{UNCOUNTED[4]}' END AS outcome,
        coalesce(x.stack, 0) AS stack, coalesce(x.stopped, 0) AS stopped,
        coalesce(x.verdict, 0) AS verdict, coalesce(x.bad_verdict, 0) AS bad_verdict
    FROM took k
    LEFT JOIN (
        SELECT drug, user_id, max(improved) AS improved, max(worsened) AS worsened,
               max(mixed OR (improved AND no_change)) AS mixed  -- one symptom helped at one time, not at another
        FROM main_effect GROUP BY drug, user_id
    ) m ON m.drug = k.drug AND m.user_id = k.user_id
    LEFT JOIN (
        SELECT drug, user_id,
               max(cds AND attribution = 'stack' AND direction = 'improved' AND NOT after_stopping) AS stack,
               max(cds AND attribution = 'target' AND after_stopping) AS stopped,
               max(domain = 'overall' AND attribution = 'target' AND NOT after_stopping) AS verdict,
               max(domain = 'overall' AND attribution = 'target' AND NOT after_stopping
                   AND direction IN ('no_change', 'worsened')) AS bad_verdict
        FROM effect GROUP BY drug, user_id
    ) x ON x.drug = k.drug AND x.user_id = k.user_id;
"""


def read_codebook(path: Path) -> tuple[list[str], list[str]]:
    """(the CDS symptoms in lower case, every label outside the status group)."""
    labels = tomllib.loads(path.read_text(encoding="utf-8")).get("label", [])
    names: dict[str, list[str]] = {}
    for label in labels:
        names.setdefault(label["group"].strip().lower(), []).append(label["name"])
    if missing := [g for g in CDS_GROUPS if g not in names]:
        raise ValueError(f"{path} has no labels in {missing}")
    if missing := {HAS, SUSPECTS, HAS_NOT} - set(names.get("status", [])):
        raise ValueError(f"{path} has no status labels {sorted(missing)}")
    symptoms = [name.lower() for g in CDS_GROUPS for name in names[g]] + ["cds overall"]
    return symptoms, [label["name"] for label in labels if label["group"].strip().lower() != "status"]


def exact_p(successes: int, n: int) -> float:
    """Two-sided exact binomial p against 50%; 1 when there is nobody to test."""
    return float(binomtest(successes, n, 0.5).pvalue) if n else 1.0


def holm(ps: list[float]) -> list[float]:
    adjusted, highest = [0.0] * len(ps), 0.0
    for rank, i in enumerate(sorted(range(len(ps)), key=ps.__getitem__)):
        highest = max(highest, min(1.0, (len(ps) - rank) * ps[i]))
        adjusted[i] = highest
    return adjusted


def supported(p_holm: float, share_or_lead: bool) -> bool:
    return p_holm < 0.05 and share_or_lead


def predictions(conn: sqlite3.Connection) -> dict:
    counted = f"outcome IN {COUNTED}"
    main, strict = [], []
    for drug in ("atomoxetine", "lisdexamfetamine"):
        main.append(conn.execute(
            f"SELECT coalesce(sum(outcome = 'improved'), 0), count(*) FROM outcome WHERE drug = ? AND {counted}",
            (drug,)).fetchone())
        strict.append(conn.execute(
            "SELECT coalesce(sum(outcome = 'improved' AND NOT bad_verdict), 0), count(*) FROM outcome "
            f"WHERE drug = ? AND ({counted} OR bad_verdict)", (drug,)).fetchone())
    both, atx, mph, only_atx, only_mph = conn.execute(
        "SELECT count(*), coalesce(sum(a), 0), coalesce(sum(m), 0), coalesce(sum(a AND NOT m), 0), "
        "coalesce(sum(m AND NOT a), 0) FROM (SELECT x.outcome = 'improved' AS a, y.outcome = 'improved' AS m "
        "FROM outcome x JOIN outcome y ON y.user_id = x.user_id AND y.drug = 'methylphenidate' "
        f"WHERE x.drug = 'atomoxetine' AND x.{counted} AND y.{counted})").fetchone()

    p3 = exact_p(only_atx, only_atx + only_mph)
    p_main = [exact_p(*pair) for pair in main] + [p3]
    p_strict = [exact_p(*pair) for pair in strict] + [p3]
    holm_main, holm_strict = holm(p_main), holm(p_strict)

    result = {}
    for i, name in enumerate(("1 atomoxetine", "2 lisdexamfetamine")):
        (k, n), (sk, sn) = main[i], strict[i]
        yes, strict_yes = supported(holm_main[i], 2 * k > n), supported(holm_strict[i], 2 * sk > sn)
        result[name] = {
            "improved": k, "out_of": n, "p": p_main[i], "p_holm": holm_main[i], "passes": yes,
            "stricter": {"improved": sk, "out_of": sn, "p": p_strict[i], "p_holm": holm_strict[i], "passes": strict_yes},
            "supported": yes and strict_yes,
        }
    yes = supported(holm_main[2], only_atx > only_mph)
    result["3 atomoxetine against methylphenidate"] = {
        "reported_on_both": both, "improved_on_atomoxetine": atx, "improved_on_methylphenidate": mph,
        "improved_only_on_atomoxetine": only_atx, "improved_only_on_methylphenidate": only_mph,
        "p": p3, "p_holm": holm_main[2], "p_holm_in_stricter_family": holm_strict[2], "passes": yes, "supported": yes,
    }
    return result


def conditions(conn: sqlite3.Connection) -> dict[str, int]:
    """Eligible authors per condition, counted in SQL from the shared grouping rules (site/conditions.toml)."""
    rules = tomllib.loads((Path(__file__).parent / "site" / "conditions.toml").read_text(encoding="utf-8"))
    conn.create_function("regexp", 2, lambda pattern, text: re.search(pattern, text, re.I) is not None, deterministic=True)
    conn.executescript("CREATE TEMP TABLE rule (name TEXT, pattern TEXT); CREATE TEMP TABLE ignored (name TEXT)")
    conn.executemany("INSERT INTO rule VALUES (?, ?)", rules["merge"].items())
    conn.executemany("INSERT INTO ignored VALUES (?)", [(name,) for name in rules["not_conditions"]])
    return dict(conn.execute("""
        WITH said AS (SELECT DISTINCT c.user_id, lower(c.condition_name) AS name FROM conditions_latest c
                      JOIN eligible USING (user_id) WHERE c.condition_type = 'illness'),
             grouped AS (SELECT s.user_id, s.name AS said, r.name FROM said s JOIN rule r ON s.name REGEXP r.pattern)
        SELECT name, count(DISTINCT user_id) FROM (
            SELECT user_id, name FROM grouped
            UNION ALL
            SELECT user_id, name FROM said WHERE name NOT IN (SELECT said FROM grouped)
                AND name NOT IN (SELECT name FROM ignored) AND NOT name REGEXP ?)
        GROUP BY name""", (rules["cds"],)))


def exploratory(conn: sqlite3.Connection, drug: str) -> dict:
    """What the exploratory section shows: overall verdicts, improvement in the joint group, and each symptom."""
    joint = f"user_id IN (SELECT user_id FROM eligible WHERE status IN ('{HAS}', '{SUSPECTS}'))"
    verdicts = """SELECT verdict, count(*) FROM (
        SELECT i.user_id, CASE WHEN count(DISTINCT r.sentiment) = 1 THEN min(r.sentiment) ELSE 'mixed' END AS verdict
        FROM treatment_reports r JOIN treatment t ON t.id = r.drug_id JOIN item i ON i.post_id = r.post_id JOIN eligible e ON e.user_id = i.user_id
        WHERE lower(t.canonical_name) = ? AND r.sentiment != 'neutral'
          AND NOT EXISTS (SELECT 1 FROM treatment_reports x WHERE x.post_id = r.post_id AND x.drug_id = r.drug_id AND x.report_id > r.report_id)
        GROUP BY i.user_id) WHERE {} GROUP BY verdict"""
    symptoms = conn.execute("""SELECT domain, sum(good AND NOT bad AND NOT other), sum(bad AND NOT good AND NOT mixed), count(*) FROM (
        SELECT domain, max(direction = 'improved') AS good, max(direction = 'worsened') AS bad, max(direction = 'mixed') AS mixed,
               max(direction IN ('mixed', 'no_change')) AS other
        FROM effect WHERE drug = ? AND attribution = 'target' AND NOT after_stopping GROUP BY domain, user_id) GROUP BY domain""", (drug,))
    return {
        "verdicts": dict(conn.execute(verdicts.format("1"), (drug,))),
        "verdicts_have_or_suspect": dict(conn.execute(verdicts.format(joint), (drug,))),
        "counted_have_or_suspect": dict(conn.execute(f"SELECT outcome, count(*) FROM outcome WHERE drug = ? AND outcome IN {COUNTED} AND {joint} GROUP BY outcome", (drug,))),
        "symptoms": {domain: {"improved": good, "worsened": bad, "out_of": n} for domain, good, bad, n in symptoms},
    }


def recalculate(db: Path, codebook: Path) -> dict:
    symptoms, labels = read_codebook(codebook)
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.execute("CREATE TEMP TABLE cds_symptom (name TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO cds_symptom VALUES (?)", [(name,) for name in symptoms])
        conn.executescript(SETUP)

        statuses = dict(conn.execute("SELECT status, count(*) FROM eligible GROUP BY status"))
        by_status = {status: statuses.get(status, 0) for status in (HAS, SUSPECTS, NOT_STATED)}
        with_items, minors, not_cds = conn.execute(
            "SELECT count(*), coalesce(sum(minor), 0), coalesce(sum(NOT minor AND status = ?), 0) FROM author",
            (HAS_NOT,)).fetchone()

        treatments = {}
        for drug in DRUGS:
            found = dict(conn.execute("SELECT outcome, count(*) FROM outcome WHERE drug = ? GROUP BY outcome", (drug,)))
            stack, stopped, verdict, bad = conn.execute(
                "SELECT coalesce(sum(stack), 0), coalesce(sum(stopped), 0), coalesce(sum(verdict), 0), "
                "coalesce(sum(bad_verdict), 0) FROM outcome WHERE drug = ?", (drug,)).fetchone()
            treatments[drug] = {
                "took_it": sum(found.values()),
                "took_it_have_or_suspect": conn.execute(
                    "SELECT count(*) FROM took JOIN eligible USING (user_id) WHERE drug = ? AND status IN (?, ?)", (drug, HAS, SUSPECTS)).fetchone()[0],
                "reported_cds_symptom_effect": sum(found.get(o, 0) for o in COUNTED),
                "counted": {o: found.get(o, 0) for o in COUNTED},
                "uncounted": {o: found.get(o, 0) for o in UNCOUNTED},
                "exploratory": exploratory(conn, drug),
                "whatever_else_they_reported": {  # these overlap with the outcomes above and each other
                    "a CDS symptom improved on a combination": stack,
                    "a CDS symptom got worse after stopping": stopped,
                    "any verdict naming no symptom": verdict,
                    "did nothing or made things worse, naming no symptom": bad,
                },
            }

        reported, denied = ({(label, status): n for label, status, n in conn.execute(
            "SELECT l.label, e.status, count(DISTINCT e.user_id) FROM post_labels_latest l "
            "JOIN item i ON i.post_id = l.post_id JOIN eligible e ON e.user_id = i.user_id "
            "WHERE l.stance = ? GROUP BY l.label, e.status", (stance,))} for stance in ("reports", "denies"))
        label_counts = {}
        for label in labels:
            have, suspect = reported.get((label, HAS), 0), reported.get((label, SUSPECTS), 0)
            label_counts[label] = {HAS: have, SUSPECTS: suspect, "both": have + suspect}

        return {
            "authors": {"with_items": with_items, "excluded_minor": minors, "excluded_do_not_have_cds": not_cds,
                        "eligible": sum(by_status.values()), "by_status": by_status},
            "treatments": treatments,
            "predictions": predictions(conn),
            "labels": label_counts,
            "labels_denied": {label: denied.get((label, HAS), 0) + denied.get((label, SUSPECTS), 0) for label in labels},
            "conditions": conditions(conn),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--codebook", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="JSON file to write; without it the result is printed")
    args = parser.parse_args()
    text = json.dumps(recalculate(args.db, args.codebook), indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
