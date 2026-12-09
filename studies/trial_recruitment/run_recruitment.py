"""Count and list the people in a recruitment database who match a trial's eligibility criteria.

    python studies/trial_recruitment/run_recruitment.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db \
        --age-min 50 --condition "pancreatic cancer" [--out report.md] [--json result.json]

Prints a markdown funnel (who is left after each criterion) and the matching people. --json writes the full
result, with each value's quote and link. The database is one the main pipeline built (README.md).
"""
import argparse
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pydantic import ValidationError  # noqa: E402

from search import ROLES, SEVERITIES, SEXES, Criteria, Result, load_people, search  # noqa: E402


def report(result: Result, shown: int = 20) -> str:
    """The funnel and the first ``shown`` people as markdown."""
    out = ["| Criterion | People left |", "|---|---:|", *(f"| {label} | {n} |" for label, n in result.funnel), ""]
    out += ["| Username | Patient | Age | Sex | Lives in | Conditions | Treatments tried | Newest post |",
            "|---|---|---:|---|---|---|---|---|"]
    for person in result.people[:shown]:
        cells = (person.label, person.relation or person.role, "" if person.age is None else f"{person.age:g}",
                 person.sex or "", person.location or "", person.named("condition"), person.named("treatment"),
                 person.url or "")
        out.append("| " + " | ".join(cell.replace("|", "/") for cell in cells) + " |")  # post text can hold a |
    if result.matched > shown:
        out.append(f"\n{result.matched - shown} more; --json writes them all.")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, required=True, help="a recruitment database the main pipeline built")
    parser.add_argument("--role", action="append", choices=ROLES,
                    help="who the author is; repeat for several (default: patient and carer)")
    parser.add_argument("--age-min", type=float)
    parser.add_argument("--age-max", type=float)
    parser.add_argument("--sex", action="append", choices=SEXES)
    parser.add_argument("--country", default="")
    parser.add_argument("--state", default="")
    parser.add_argument("--city", default="")
    parser.add_argument("--condition", action="append", default=[], help="whole words of a condition's name; repeat for several")
    parser.add_argument("--any-condition", action="store_true", help="one of the conditions is enough (OR), instead of all (AND)")
    parser.add_argument("--exclude-condition", action="append", default=[],
                        help="leave out anyone who has stated this condition; repeat for several")
    parser.add_argument("--severity", action="append", choices=SEVERITIES, help="when stated")
    parser.add_argument("--treatment", action="append", default=[], help="a canonical treatment name; repeat for several")
    parser.add_argument("--all-treatments", action="store_true", help="need every treatment (AND), instead of any (OR)")
    parser.add_argument("--exclude-treatment", action="append", default=[],
                        help="leave out anyone whose posts name this treatment; repeat for several")
    parser.add_argument("--reported-only", action="store_true", help="count only the author's own reported use")
    parser.add_argument("--keyword", action="append", default=[], help="a phrase in any of the person's posts; repeat for several")
    parser.add_argument("--active-within-days", type=int, help="counted back from the newest post in the database")
    parser.add_argument("--include-unknown", action="store_true", help="keep people whose filtered age, sex or place is unknown")
    parser.add_argument("--include-deceased", action="store_true", help="keep patients reported to have died")
    parser.add_argument("--include-minor-authors", action="store_true", help="keep authors who may be under 18")
    parser.add_argument("--out", type=Path, help="write the markdown here instead of stdout")
    parser.add_argument("--json", type=Path, help="write the full result, with quotes and links, here")
    args = parser.parse_args()
    try:
        criteria = Criteria(
            **({"roles": args.role} if args.role else {}), age_min=args.age_min, age_max=args.age_max,
            sexes=args.sex or [], country=args.country, state=args.state, city=args.city, conditions=args.condition,
            any_condition=args.any_condition, exclude_conditions=args.exclude_condition,
            severities=args.severity or [], treatments=args.treatment, any_treatment=not args.all_treatments,
            exclude_treatments=args.exclude_treatment, reported_use_only=args.reported_only, keywords=args.keyword,
            active_within_days=args.active_within_days, include_unknown=args.include_unknown,
            include_deceased=args.include_deceased, include_minor_authors=args.include_minor_authors)
    except ValidationError as error:
        problem = error.errors()[0]
        parser.error(f"{' '.join(map(str, problem['loc'])) or 'criteria'}: {problem['msg']}")
    if not args.db.exists():
        sys.exit(f"{args.db} doesn't exist. Build it with the main pipeline first: see README.md.")

    from utilities.db import open_db  # here, not at the top: utilities reads the LLM settings on import

    with closing(open_db(args.db)) as conn:
        result = search(conn, load_people(conn), criteria)
    text = report(result)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    if args.json:
        args.json.write_text(result.model_dump_json(indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
