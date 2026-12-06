"""Who has been sent the invitation and who asked not to hear from us, so nobody is asked twice.

A small SQLite database, given to the page with --contacts. Use one for every community, because a person
can post in several. Rows are only added: "messaged" when a recruiter has sent the invitation, "opted out"
when the person replies that they don't want it. It names people, so it stays with the recruitment
databases, outside the repository.
"""
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from utilities.db import open_db

MESSAGED, OPTED_OUT = "messaged", "opted out"
# Created when missing, as utilities.db creates report_doses.
CONTACTS_DDL = """
CREATE TABLE IF NOT EXISTS contacts (
    username     TEXT NOT NULL COLLATE NOCASE,  -- Reddit names ignore case
    status       TEXT NOT NULL CHECK (status IN ('messaged', 'opted out')),
    contacted_at INTEGER NOT NULL           -- Unix time
);
"""


def is_record(path: Path) -> bool:
    """Whether ``path`` is a contact record, or the empty file that starts one: not the recruitment database
    or another given by mistake, which would gain a contacts table and show nobody as contacted."""
    if path.stat().st_size == 0:
        return True
    try:
        with closing(open_db(path)) as conn:
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite!_%' ESCAPE '!'")
            return {name for (name,) in tables} == {"contacts"}  # SQLite's own tables (sqlite_stat1) aside
    except sqlite3.DatabaseError:  # not a database at all, such as a CSV file
        return False


def statuses(path: Path) -> dict[str, tuple[str, int]]:
    """{lower-case username: (status, time)}. An opt-out outranks any message, whatever the order."""
    with closing(open_db(path)) as conn:
        conn.executescript(CONTACTS_DDL)
        rows = conn.execute("SELECT lower(username), status, contacted_at FROM contacts "
                            "ORDER BY status = 'opted out', contacted_at")
        return {name: (status, when) for name, status, when in rows}  # a later row wins, and opt-outs come last


def record(path: Path, username: str, status: str) -> None:
    """Add one row, at the current time."""
    with closing(open_db(path)) as conn:
        conn.executescript(CONTACTS_DDL)
        with conn:
            conn.execute("INSERT INTO contacts (username, status, contacted_at) VALUES (?, ?, ?)",
                         (username, status, int(time.time())))
