"""What every r/SCT study script shares: who counts, posting levels, periods, and where files live."""
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from import_posts import DELETED_USER_ID  # noqa: E402
from patientpunk._utils import clean_text  # noqa: E402

LEVELS = ("1", "2-4", "5-19", "20+")
PERIODS = ("2012-2020", "2021-2023", "2024-2026")

# An age under 18 stated in the present tense. Only a screen for the first reading, before the
# demographics step has run: "when I was 15" must not remove an adult who is looking back.
_NUM = r"1[0-7]"
STATED_MINOR = re.compile(
    rf"\b(?:i['’]?m|i am)\s+(?:only\s+|just\s+|currently\s+|an?\s+)*{_NUM}\b(?!\s*(?:%|mg|g\b|lbs?|kg|days?|weeks?|months?|hours?|minutes?|years?\s+(?!old)|/|\.\d|:))"
    rf"|\bas an?\s+{_NUM}[\s-]*(?:yo\b|y/o|years?[\s-]old)"
    rf"|\b(?:i|me|i['’]?m)\s*[\(\[]\s*(?:{_NUM}\s*[mf]|[mf]\s*{_NUM})\b"
    rf"|[\(\[]\s*(?:{_NUM}\s*[mf]|[mf]\s*{_NUM})\s*[\)\]]", re.IGNORECASE)


MAX_UNREAD = 0.005  # the largest share of items the model may have failed to read


def minors(conn: sqlite3.Connection) -> set[str]:
    """Authors who ever stated an age under 18, plus those with an item the demographics step could not read:
    their age claims are incomplete, so they can't be ruled out."""
    unread = {i["user_id"] for i in usable_items(conn)
              if not conn.execute("SELECT 1 FROM demographics_post_runs WHERE post_id = ?", (i["post_id"],)).fetchone()}
    return unread | {u for (u,) in conn.execute("SELECT user_id FROM user_profiles_latest WHERE ever_minor = 1")}


def require_complete(conn: sqlite3.Connection, drugs: tuple[str, ...]) -> None:
    """Stop when the model left more than a few items unread: a missing answer must never count as "no"."""
    ids = {i["post_id"] for i in usable_items(conn)}
    ran = lambda kind: {p for (p,) in conn.execute(  # noqa: E731
        "SELECT post_id FROM post_runs JOIN extraction_runs USING (run_id) WHERE extraction_type = ?", (kind,))}
    reports = [(r, p) for r, p in conn.execute(
        f"SELECT MAX(tr.report_id), tr.post_id FROM treatment_reports tr JOIN treatment t ON t.id = tr.drug_id "
        f"WHERE lower(t.canonical_name) IN ({', '.join('?' * len(drugs))}) GROUP BY tr.post_id, tr.drug_id", drugs) if p in ids]
    read = {r for (r,) in conn.execute("SELECT report_id FROM report_runs JOIN extraction_runs USING (run_id) WHERE extraction_type = 'report_effects'")}
    unread = {"demographics": (len(ids - ran("demographics")), len(ids)), "labels": (len(ids - ran("post_labels")), len(ids)),
              "effects": (sum(r not in read for r, _ in reports), len(reports))}
    print("Not read by the model: " + ", ".join(f"{name} {k} of {n}" for name, (k, n) in unread.items()))
    if any(k > MAX_UNREAD * n for k, n in unread.values()):
        sys.exit(f"More than {MAX_UNREAD:.1%} unread in a step. Run run_extraction.py again before counting anything.")


def level(items: int) -> str:
    return LEVELS[0] if items == 1 else LEVELS[1] if items < 5 else LEVELS[2] if items < 20 else LEVELS[3]


def period(timestamp: int) -> str:
    year = datetime.fromtimestamp(timestamp, timezone.utc).year
    return PERIODS[0] if year <= 2020 else PERIODS[1] if year <= 2023 else PERIODS[2]


def read_only(db: Path) -> sqlite3.Connection:
    if not db.exists():
        sys.exit(f"{db} doesn't exist")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def usable_items(conn: sqlite3.Connection) -> list[dict]:
    """Every item with text by a known author, with its author's posting level and its period."""
    items = []
    for row in conn.execute("SELECT post_id, parent_id, user_id, title, body_text, post_date FROM posts "
                            "WHERE user_id != ? ORDER BY post_id", (DELETED_USER_ID,)):
        text = "\n\n".join(filter(None, (clean_text(row["title"]) if row["parent_id"] is None else "", clean_text(row["body_text"]))))
        if text:
            items.append({**dict(row), "text": text, "period": period(row["post_date"])})
    counts: dict[str, int] = {}
    for item in items:
        counts[item["user_id"]] = counts.get(item["user_id"], 0) + 1
    return [{**item, "level": level(counts[item["user_id"]])} for item in items]
