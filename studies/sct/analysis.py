"""Every number the study publishes, from the extracted database to one JSON file of aggregates.

    uv run python studies/sct/analysis.py --db <database> --codebook <codebook.toml> --out results.json [--accuracy accuracy.json]

Written before any result existed. The output has counts only: no usernames, post ids or text.
"""
import argparse
import json
import re
import tomllib
from collections import Counter
from itertools import combinations
from pathlib import Path

from authors import (CDS_GROUPS, COUNTED, DRUGS, HAS, NOT_STATED, SUSPECTS, Author, cds_domains, load_authors, load_codebook,
                     treatment_outcome)
from scipy.stats import binomtest
from sct_data import LEVELS, PERIODS, read_only, require_complete

ALPHA = 0.05
CONDITIONS = Path(__file__).parent / "site" / "conditions.toml"
# Side effects by name, fixed before any result: the common ones on the three drugs' labels. The first match counts.
SIDE_EFFECTS = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in {
    "suicidal thoughts": r"suicid|self.?harm",
    "psychosis or mania": r"psycho(sis|tic)|hallucinat|paranoi|\bmani[ac]",
    "chest pain or fainting": r"chest|faint(?!ly)|syncope",
    "heart rate or blood pressure": r"heart|pulse|palpitat|tachycard|blood pressure|hypertens",
    "liver problems": r"liver|jaundice",
    "sleep problems": r"insomnia|sleepless|(sleep|sleeping)\b(?!i)|nightmare|dreams",
    "tiredness or sleepiness": r"tired|fatigue|sleepi|drows|sedat|letharg|exhaust",
    "nausea or stomach problems": r"nause|vomit|stomach|constipat|diarrh|digest|gastr|bowel",
    "appetite or weight": r"appetite|weight|hunger|eating",
    "anxiety or agitation": r"anxi|panic|agitat|restless|jitter|nervous|on edge",
    "irritability or anger": r"irritab|anger|angry|rage|aggress",
    "low mood or feeling flat": r"depress|low mood|sad|blunt|numb|flat|zombie|emotion|anhedon",
    "sexual or urinary problems": r"sex|libido|erect|ejacul|orgasm|testic|urin|\bpee",
    "headache or dizziness": r"headache|migraine|dizz|lighthead",
    "dry mouth or sweating": r"dry mouth|thirst|sweat",
    "crash as it wears off": r"crash|wear(s|ing)? off|come.?down|rebound",
}.items()}
MIN_COUNT, MIN_PERCENT = 10, 30


def share(k: int, n: int) -> dict:
    """k of n under the small-cell rule: nothing under 10, the count only under 30, then a share with its 95% Wilson interval."""
    if n < MIN_COUNT:
        return {"shown": "too few reports"}
    if n < MIN_PERCENT:
        return {"shown": "count", "k": k, "n": n}
    ci = binomtest(k, n).proportion_ci(method="wilson")
    return {"shown": "percent", "k": k, "n": n, "share": round(k / n, 4), "low": round(float(ci.low), 4), "high": round(float(ci.high), 4)}


def harm(k: int, n: int) -> dict:
    """What is never hidden for being rare, like a reported harm: under 10 authors it is named, without a count."""
    return share(k, n) if k >= MIN_COUNT else {"shown": "reported by fewer than 10" if k else "none reported"}


def outcomes(results: Counter) -> dict:
    """The four outcomes of the authors with a CDS-symptom effect. When "worsened" is too rare to count, it could be
    worked out from the others, so "mixed" is given only together with it."""
    n = sum(results[r] for r in COUNTED)
    table = {r: harm(results[r], n) if r == "worsened" else share(results[r], n) for r in COUNTED}
    if 0 < results["worsened"] < MIN_COUNT <= n:
        table["mixed"] = {"shown": "given together with worsened"}
        table["mixed or worsened"] = share(results["mixed"] + results["worsened"], n)
    return table


# The harm counts in a treatment table: where each sits.
HARMS = (("side_effect_of_took",), ("side_effect_of_improved",), ("outcomes_of_cds_effect", "worsened"), ("no_symptom_named_of_took", "made things worse"))


def harm_cell(table: dict, where: tuple[str, ...]) -> dict:
    for key in where:
        table = table[key]
    return table


def hide_harm(table: dict, where: tuple[str, ...]) -> None:
    """Hide one harm count, and in an outcomes table everything it could be worked out from."""
    hidden = {"shown": "hidden: it would give away a smaller group's count"}
    *outer, cell = where
    if outer == ["outcomes_of_cds_effect"]:
        o = table[outer[0]]
        both = o["mixed"]["k"] + o["worsened"]["k"]
        table[outer[0]] = o | {"worsened": hidden, "mixed": {"shown": "given together with worsened"}, "mixed or worsened": share(both, o["worsened"]["n"])}
    elif outer:
        table[outer[0]] = table[outer[0]] | {cell: hidden}
    else:
        table[cell] = hidden


def protect(parts: list[dict], total: dict | None = None) -> list[dict]:
    """Treatment tables whose groups add up to a published total: when one group alone has a hidden harm count, hide
    the next smallest too, or subtraction would give it. When the ``total``'s own count is hidden, adding up the
    groups must not give that away either."""
    for where in HARMS:
        cells = [harm_cell(t, where) for t in parts]
        unknown = sum("k" not in c and c["shown"] != "none reported" for c in cells)
        if unknown == 1 or (unknown == 0 and total and harm_cell(total, where)["shown"].startswith("hidden")):
            if known := [t for t in parts if "k" in harm_cell(t, where)]:
                hide_harm(min(known, key=lambda t: harm_cell(t, where)["k"]), where)
    return parts


def who(counts: Counter, n: int) -> dict:
    """A table about who people are: counts under 10 are hidden too, as one total when there are several."""
    shown = {value: share(k, n) for value, k in counts.most_common() if k >= MIN_COUNT}
    return shown | ({"other, each under 10": {"shown": "hidden"}} if len(shown) < len(counts) else {})


def other_conditions(rows) -> Counter:
    """Authors per condition, from (author, condition name): one author counts once per condition, however they spell it.
    CDS itself and words that name no condition are left out; site/conditions.toml has the rules."""
    rules = tomllib.loads(CONDITIONS.read_text(encoding="utf-8"))
    merge = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in rules["merge"].items()}
    cds, people = re.compile(rules["cds"], re.IGNORECASE), {}
    for user, said in rows:
        names = [name for name, pattern in merge.items() if pattern.search(said)]
        if not names and not cds.search(said) and said.lower() not in rules["not_conditions"]:
            names = [said.lower()]
        for name in names:
            people.setdefault(name, set()).add(user)
    return Counter({name: len(users) for name, users in people.items()})


def holm(p_values: list[float]) -> list[float]:
    order, adjusted, highest = sorted(range(len(p_values)), key=p_values.__getitem__), [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        highest = max(highest, min(1.0, p_values[i] * (len(p_values) - rank)))
        adjusted[i] = highest
    return adjusted


def corrected(k: int, n: int, accuracy: dict | None) -> float | None:
    """The share improved, allowing for the pilot's error rates: ``improved_recall`` of true improvements
    and ``not_improved_recall`` of the rest are labeled right (the Rogan-Gladen estimate)."""
    if not accuracy or n < MIN_PERCENT:
        return None
    gain = accuracy["improved_recall"] + accuracy["not_improved_recall"] - 1
    return round(min(1.0, max(0.0, (k / n + accuracy["not_improved_recall"] - 1) / gain)), 4) if gain > 0 else None


def treatment(authors: list[Author], drug: str, accuracy: dict | None = None, among: int | None = None) -> dict:
    """One drug among ``authors``: outcomes, and every denominator the plan asks for. ``among`` replaces the number
    of authors when they were picked for having taken it."""
    took = [a.outcomes[drug] for a in authors if drug in a.outcomes]
    results = Counter(o.result for o in took)
    effect = sum(results[r] for r in COUNTED)
    unnamed = Counter(o.verdict for o in took if o.verdict)  # also from authors who name a symptom elsewhere
    any_outcome = sum(o.reported for o in took)
    return {
        "took": share(len(took), among or len(authors)),
        "any_outcome_of_took": share(any_outcome, len(took)),
        "cds_effect_of_took": share(effect, len(took)),
        "outcomes_of_cds_effect": outcomes(results),
        "improved_of_took": share(results["improved"], len(took)),
        "improved_corrected": corrected(results["improved"], effect, accuracy),
        "no_symptom_named_of_took": {v: harm(unnamed[v], len(took)) if v == "made things worse" else share(unnamed[v], len(took))
                                     for v in ("helped", "did nothing", "made things worse", "mixed")},
        "side_effect_of_took": harm(sum(o.side_effects for o in took), len(took)),
        "side_effect_of_improved": harm(sum(o.side_effects for o in took if o.result == "improved"), results["improved"]),
        "not_counted": {r: share(results[r], len(took)) for r in ("combination only", "after stopping only", "not credited")},
    }


def sentiment(authors: list[Author], drug: str) -> dict:
    """Whether the drug helped with anything, in each author's own overall verdict. Posts that disagree make it mixed."""
    said = [a.sentiment[drug] for a in authors if drug in a.sentiment]
    verdicts = Counter(next(iter(s)) if len(s) == 1 else "mixed" for s in said)
    return {"verdict_of_took": share(len(said), sum(drug in a.outcomes for a in authors)),
            **{v: share(verdicts[v], len(said)) for v in ("positive", "mixed", "negative")}}


def side_effects(authors: list[Author], drug: str) -> dict:
    """Authors who name each side effect the drug gave them. Rare ones are named without a count."""
    took = [a for a in authors if drug in a.effects]
    named = Counter()
    for a in took:
        named.update({next((name for name, pattern in SIDE_EFFECTS.items() if pattern.search(e.symptom)), "another side effect")
                      for e in a.effects[drug] if e.domain == "side effect" and e.direction == "worsened" and e.attribution == "target" and not e.after_stopping})
    return {name: harm(k, len(took)) for name, k in named.most_common() if len(took) >= MIN_COUNT or name != "another side effect"}


def symptom_table(authors: list[Author], drug: str, domains: list[str]) -> dict:
    """Treatment x symptom: each symptom judged alone."""
    table = {}
    for domain in domains:
        results = Counter(treatment_outcome(a.effects[drug], frozenset([domain])).result for a in authors if drug in a.effects)
        table[domain] = outcomes(results) if any(results[r] for r in COUNTED) else {}
    return table


def predictions(authors: list[Author]) -> list[dict]:
    """The three stamped predictions, Holm-corrected, each with the plan's stricter repeat."""
    def one_drug(drug: str, strict: bool) -> tuple[int, int]:
        k = n = 0
        for o in (a.outcomes[drug] for a in authors if drug in a.outcomes):
            unhelped = strict and o.unhelped
            n += o.result in COUNTED or unhelped
            k += o.result == "improved" and not unhelped
        return k, n

    both = [(a.outcomes["atomoxetine"].result == "improved", a.outcomes["methylphenidate"].result == "improved") for a in authors
            if all(d in a.outcomes and a.outcomes[d].result in COUNTED for d in ("atomoxetine", "methylphenidate"))]
    only_atomoxetine, only_methylphenidate = both.count((True, False)), both.count((False, True))
    pairs = (only_atomoxetine, only_atomoxetine + only_methylphenidate)

    def judge(tests: list[tuple[int, int]]) -> list[tuple[float, str]]:
        adjusted = holm([binomtest(k, n).pvalue if n else 1.0 for k, n in tests])
        return [(p, "inconclusive" if p >= ALPHA else "supported" if k * 2 > n else "contradicted") for p, (k, n) in zip(adjusted, tests)]

    main = [one_drug("atomoxetine", False), one_drug("lisdexamfetamine", False), pairs]
    strict = [one_drug("atomoxetine", True), one_drug("lisdexamfetamine", True), pairs]
    texts = ("Among authors reporting a CDS-symptom effect of atomoxetine, more than half report improvement",
             "Among authors reporting a CDS-symptom effect of lisdexamfetamine, more than half report improvement",
             "Among authors reporting on both, more report improvement on atomoxetine than on methylphenidate")
    out = []
    for text, (k, n), (p, answer), (sk, sn), (sp, strict_answer) in zip(texts, main, judge(main), strict, judge(strict)):
        final = answer if answer != "supported" or strict_answer == "supported" else "not supported: the stricter count changes the answer"
        out.append({"prediction": text, "estimate": share(k, n), "p_holm": round(p, 5), "answer": final,
                    "stricter_count": {"estimate": share(sk, sn), "p_holm": round(sp, 5), "answer": strict_answer}})
    out[2]["improved_of_both"] = {"atomoxetine": share(sum(a for a, _ in both), len(both)), "methylphenidate": share(sum(m for _, m in both), len(both))}
    return out


def label_table(authors: list[Author], groups: dict[str, str]) -> dict:
    """How many authors report each symptom, theme or impact, and how many deny it (no count under 10)."""
    n = len(authors)
    return {l: {"group": g, "reports": share(sum(l in a.labels for a in authors), n), "denies": harm(sum(l in a.denies for a in authors), n)}
            for l, g in groups.items() if g != "status"}


def together(authors: list[Author], symptoms: list[str]) -> list[dict]:
    """Pairs of symptoms at least 10 authors report, in one post and at any time."""
    ever, same = Counter(), Counter()
    for a in authors:
        ever.update(combinations([s for s in symptoms if s in a.labels], 2))
        same.update({pair for labels in a.post_labels for pair in combinations([s for s in symptoms if s in labels], 2)})
    return [{"pair": list(pair), "authors_ever": n, "authors_same_post": same[pair] if same[pair] >= MIN_COUNT else "under 10"}
            for pair, n in ever.most_common() if n >= MIN_COUNT]


def analyse(conn, codebook: Path, accuracy: dict | None = None) -> dict:
    groups, _ = load_codebook(codebook)
    authors = list(load_authors(conn, groups).values())
    has = [a for a in authors if a.status == HAS]
    either = [a for a in authors if a.status in (HAS, SUSPECTS)]
    scopes = {"all eligible r/SCT authors": authors, "say they have CDS": has, "suspect CDS": [a for a in authors if a.status == SUSPECTS],
              "say they have or suspect CDS": either}
    fog = [l for l in groups if l.lower() == "brain fog"]
    variants = {"brain fog counted as a CDS symptom": cds_domains(groups, also=tuple(fog)),
                "without low activity": cds_domains(groups, within=CDS_GROUPS[:2]),
                **{f"{g} only": cds_domains(groups, within=(g,), overall=False) for g in CDS_GROUPS},
                "CDS overall only": cds_domains(groups, within=())}
    varied = {name: list(load_authors(conn, groups, cds).values()) for name, cds in variants.items()}
    symptoms = [l for l, g in groups.items() if g in (*CDS_GROUPS, "other symptom")]
    ids = {a.user_id for a in authors}
    profiles = [r for r in conn.execute("SELECT user_id, age, sex, location FROM user_profiles_latest") if r[0] in ids]
    conditions = other_conditions(r for r in conn.execute(
        "SELECT user_id, condition_name FROM conditions_latest WHERE condition_type = 'illness'") if r[0] in ids)
    age = Counter("under 25" if r[1] < 25 else "25 to 34" if r[1] < 35 else "35 to 44" if r[1] < 45 else "45 or over" for r in profiles if r[1])
    sex = Counter(r[2] for r in profiles if r[2])

    def treated(drug: str) -> dict:
        main = {scope: treatment(people, drug, accuracy) for scope, people in scopes.items()}
        joint = main["say they have or suspect CDS"]
        protect([joint, treatment([a for a in authors if a.status == NOT_STATED], drug)])  # with the rest, they add up to all
        protect([main["say they have CDS"], main["suspect CDS"]], total=joint)
        by_level = [treatment([a for a in authors if a.level == l], drug) for l in LEVELS]
        by_period = [treatment([a for a in authors if a.effect_period.get(drug) == p], drug, among=sum(p in a.active for a in authors)) for p in PERIODS]
        return {"main": main, "sentiment": {scope: sentiment(scopes[scope], drug) for scope in ("all eligible r/SCT authors", "say they have or suspect CDS")},
                "repeated_with": {name: treatment(people, drug) for name, people in varied.items()},
                "by_posting_level": dict(zip(LEVELS, protect(by_level))), "by_period": dict(zip(PERIODS, protect(by_period))),
                "side_effects": side_effects(authors, drug),
                "by_symptom": symptom_table(authors, drug, [s.lower() for s in symptoms] + ["cds overall"])}

    return {
        "authors": len(authors),
        "status": {s: share(sum(a.status == s for a in authors), len(authors)) for s in (HAS, SUSPECTS, NOT_STATED)}
                  | {"say they have or suspect CDS": share(len(either), len(authors))},
        "predictions": predictions(authors),
        "predictions_repeated_in_have_or_suspect": predictions(either),
        "treatments": {drug: treated(drug) for drug in DRUGS},
        "labels": {scope: label_table(people, groups) for scope, people in scopes.items() if scope != "all eligible r/SCT authors"},
        "labels_by_posting_level": {l: label_table([a for a in either if a.level == l], groups) for l in LEVELS},
        "labels_by_period": {p: label_table([a for a in either if a.period == p], groups) for p in PERIODS},
        "symptoms_together": together(either, symptoms),
        "who": {
            "age": who(age, len(authors)),
            "sex": who(sex, len(authors)),
            "country": who(Counter(r[3].split(" / ")[0] for r in profiles if r[3]), len(authors)),
            "conditions": who(conditions, len(authors)),
            # The total is left out when it would give away a hidden small count.
            "stated": {name: share(sum(c.values()), len(authors)) if min(c.values(), default=0) >= MIN_COUNT else {"shown": "hidden"}
                       for name, c in (("age", age), ("sex", sex))},
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--codebook", required=True, type=Path)
    parser.add_argument("--accuracy", type=Path, help='The pilot\'s {"improved_recall": .., "not_improved_recall": ..}')
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    accuracy = json.loads(args.accuracy.read_text()) if args.accuracy else None
    with read_only(args.db) as conn:
        require_complete(conn, DRUGS)
        args.out.write_text(json.dumps(analyse(conn, args.codebook, accuracy), indent=2) + "\n")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
