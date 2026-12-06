#!/usr/bin/env python3
"""Count and list the people in a community's recruitment database who match a trial's criteria.

Run from studies/trial_recruitment, once the main pipeline has built the database (README.md):

    python run_recruitment.py pancreaticcancer --age-min 50 --condition "pancreatic cancer"
    streamlit run recruitment/app.py -- pancreaticcancer
"""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent))

from recruitment import DATABASE, study_dir

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__.splitlines()[0])
console = Console()
Many = Annotated[list[str] | None, typer.Option()]


@app.command()
def search(
    subreddit: str,
    age_min: float | None = None,
    age_max: float | None = None,
    sex: Many = None,
    country: str = "",
    state: str = "",
    city: str = "",
    condition: Many = None,
    treatment: Many = None,
    keyword: Many = None,
    include_unknown: bool = False,
    out: Annotated[Path | None, typer.Option(help="Write the full result here as JSON.")] = None,
) -> None:
    """Count and list the people who match the criteria. The web page offers every criterion."""
    from recruitment.search import Criteria, load_people
    from recruitment.search import search as run_search

    try:
        criteria = Criteria(age_min=age_min, age_max=age_max, sexes=sex or [], country=country, state=state, city=city,
                            conditions=condition or [], treatments=treatment or [], keywords=keyword or [],
                            include_unknown=include_unknown)
    except ValidationError as error:
        problem = error.errors()[0]
        console.print(f"[red]{escape(' '.join(map(str, problem['loc'])) or 'criteria')}: {escape(problem['msg'])}[/red]")
        raise typer.Exit(1) from None
    try:
        db = study_dir(subreddit) / DATABASE
    except ValueError as error:
        console.print(f"[red]{escape(str(error))}[/red]")
        raise typer.Exit(1) from None
    if not db.exists():
        console.print(f"[red]{db} doesn't exist.[/red] Build it with the main pipeline first: see README.md.")
        raise typer.Exit(1)
    with closing(sqlite3.connect(db)) as conn:
        result = run_search(conn, load_people(conn), criteria)
    funnel = Table("Criterion", "People left", title=f"r/{subreddit}")
    for label, left in result.funnel:
        funnel.add_row(escape(label), str(left))  # labels quote the criteria as typed
    console.print(funnel)
    people = Table("Username", "Patient", "Age", "Sex", "Lives in", "Conditions", "Treatments tried", "Newest post")
    for p in result.people[:20]:
        named = {kind: ", ".join(f.value for f in p.facts if f.field == kind) for kind in ("condition", "treatment")}
        cells = (p.username or f"#{p.person_id[:10]}", p.relation or p.role, "" if p.age is None else f"{p.age:g}", p.sex, p.location,
                 named["condition"], named["treatment"], p.url)
        people.add_row(*(escape(cell or "") for cell in cells))  # post text, not Rich markup: "[/b]" would end the run
    console.print(people)
    if out:
        out.write_text(result.model_dump_json(indent=2), encoding="utf-8")


if __name__ == "__main__":
    app()
