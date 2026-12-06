#!/usr/bin/env python3
"""Build and search a small trial-recruitment database for one patient community. Run from studies/trial_recruitment:

    python run_recruitment.py load pancreaticcancer --posts r_pancreaticcancer_posts.jsonl --comments r_pancreaticcancer_comments.jsonl
    python run_recruitment.py fetch pancreaticcancer --months 12      (instead of load: ask the archive's API)
    python run_recruitment.py build pancreaticcancer --dry-run
    python run_recruitment.py build pancreaticcancer
    python run_recruitment.py search pancreaticcancer --age-min 50 --condition "pancreatic cancer"
    streamlit run recruitment/app.py -- pancreaticcancer
"""
import json
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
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


def _existing(path: Path, hint: str) -> Path:
    if not path.exists():
        console.print(f"[red]{path} doesn't exist.[/red] {hint}")
        raise typer.Exit(1)
    return path


def _write_corpus(subreddit: str, corpus: list[dict]) -> None:
    folder = study_dir(subreddit)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "corpus.json").write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
    dates = f", {corpus[0]['created_utc'][:10]} to {corpus[-1]['created_utc'][:10]}," if corpus else ""
    console.print(f"{len(corpus)} posts and {sum(len(post['comments']) for post in corpus)} comments{dates} "
                  f"written to {folder / 'corpus.json'}")


@app.command()
def load(subreddit: str, posts: Annotated[Path, typer.Option(exists=True, dir_okay=False)],
         comments: Annotated[Path, typer.Option(exists=True, dir_okay=False)]) -> None:
    """Make the corpus from the two files the Arctic Shift download tool wrote for the subreddit."""
    from recruitment.fetch import read_download

    _existing(study_dir(subreddit).parent.parent, "Create it, or set PATIENTPUNK_DATA.")
    _write_corpus(subreddit, read_download(posts, comments))


@app.command()
def fetch(subreddit: str, months: Annotated[int, typer.Option(min=1)] = 12) -> None:
    """Instead of load: download the subreddit's last MONTHS months from the Arctic Shift API (slower)."""
    from recruitment.fetch import fetch_corpus

    _existing(study_dir(subreddit).parent.parent, "Create it, or set PATIENTPUNK_DATA.")
    before = datetime.now(UTC).replace(microsecond=0)
    _write_corpus(subreddit, fetch_corpus(subreddit, before - timedelta(days=30.44 * months), before))


@app.command()
def build(subreddit: str, dry_run: bool = False) -> None:
    """Import the fetched corpus and run the pipeline on it. --dry-run only reports what would be sent."""
    from recruitment import build as stages

    _existing(study_dir(subreddit) / stages.CORPUS, f"Run: load {subreddit} (or fetch {subreddit})")
    console.print(stages.build(subreddit, dry_run))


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
    with closing(sqlite3.connect(_existing(study_dir(subreddit) / DATABASE, f"Run: build {subreddit}"))) as conn:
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
