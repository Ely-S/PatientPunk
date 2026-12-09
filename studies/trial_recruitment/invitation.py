"""The invitation a recruiter sends by hand: a link to Reddit's own message page, addressed and filled
in. Nothing is sent from here; the recruiter reads the message on Reddit and presses Send.

The text lives in invitation.txt: a "Subject:" line, then the message, where {username} is the
person's username. It must not say what we read about the person's health.
"""
from pathlib import Path
from urllib.parse import urlencode


def template() -> str:
    """invitation.txt as it is now: read on each use, so an edit reaches a running page."""
    return Path(__file__).with_name("invitation.txt").read_text(encoding="utf-8")


PLACEHOLDER = "PLACEHOLDER"  # in the text until the trial's approved wording replaces it


def split(template: str) -> tuple[str, str]:
    """(subject, message) from a template whose first line is "Subject: ..."."""
    subject, _, message = template.partition("\n")
    return subject.removeprefix("Subject:").strip(), message.strip()


def compose_link(username: str, subject: str, message: str) -> str:
    """Reddit's message page addressed to ``username``, with the subject and message filled in."""
    subject, message = (text.replace("{username}", username) for text in (subject, message))
    return "https://www.reddit.com/message/compose/?" + urlencode({"to": username, "subject": subject, "message": message})
