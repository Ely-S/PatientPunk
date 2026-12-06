"""Trial-recruitment search over a database the main pipeline built (see the study's README.md).

search answers a set of eligibility criteria with counts and the matching people;
run_recruitment.py is the command line and app.py the web page.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the repository: studies/trial_recruitment/recruitment/
sys.path.insert(0, str(ROOT / "src"))  # the pipeline modules the search reads with

DATABASE = "recruitment.db"


def study_dir(subreddit: str) -> Path:
    """Where one community's corpus and database live: outside the checkout (AGENTS.md)."""
    if not subreddit.replace("_", "").isalnum():  # "r/name" or "../name" would be a path, not a folder name
        raise ValueError(f"{subreddit!r} isn't a subreddit name; give it without r/")
    data = os.environ.get("PATIENTPUNK_DATA") or ROOT.parent / "PatientPunk_data"
    return Path(data) / "trial_recruitment" / subreddit.lower()
