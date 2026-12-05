"""Trial-recruitment search: a small database built with the main pipeline, and a way to search it.

fetch pulls one subreddit, patient_role adds who the patient is (the author, or someone they care
for) to what the demographics pipeline reads, build runs the stages, and search answers a set of
eligibility criteria with counts and the matching people. src/run_recruitment.py is the command
line and app.py the web page. See docs/architecture/trial-recruitment-search.md.
"""
import os
from pathlib import Path

DATABASE = "recruitment.db"


def study_dir(subreddit: str) -> Path:
    """Where one community's corpus and database live: outside the checkout (AGENTS.md)."""
    if not subreddit.replace("_", "").isalnum():  # "r/name" or "../name" would be a path, not a folder name
        raise ValueError(f"{subreddit!r} isn't a subreddit name; give it without r/")
    data = os.environ.get("PATIENTPUNK_DATA") or Path(__file__).resolve().parents[3] / "PatientPunk_data"
    return Path(data) / "trial_recruitment" / subreddit.lower()
