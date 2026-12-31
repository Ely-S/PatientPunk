"""From the reading notes to a codebook that can be approved.

    codebook_tools.py notes --reading data/sct/reading [--log <log.jsonl>]
        writes themes.md (every theme: counts, history, posts to look at) and codebook_themes.toml (one
        unfinished [[label]] per theme) into the reading folder. Both stay out of Git: post ids lead to authors.
        Without --log it uses log.jsonl (a person's reading) if there is one, else log_sol.jsonl (the model's).
    codebook_tools.py check --codebook <codebook.toml> --db <corpus>
        lists everything that stops the codebook being approved, and exits 1 if there is anything.
"""
import argparse
import json
import re
import sqlite3
import sys
import tomllib
from collections import Counter
from pathlib import Path

from authors import CDS_GROUPS, CDS_OVERALL, HAS, NOT, SUSPECTS
from local_page import Log
from reading_page import themes
from sct_data import LEVELS, PERIODS, read_only

EFFECTS = (CDS_OVERALL, "side effect", "other effect", "overall")
SHARED_WORDS = 5  # an example sharing this many words in a row with a post is not clearly invented
_WORD = re.compile(r"[^\W_]+")


# ── The reading notes ────────────────────────────────────────────────────────

def find_log(reading: Path) -> Path:
    for name in ("log.jsonl", "log_sol.jsonl"):
        if (reading / name).exists():
            return reading / name
    sys.exit(f"No log.jsonl or log_sol.jsonl in {reading}: nothing has been read yet")


def current_names(log: Log, name: str, since: int) -> set[str]:
    """What a theme ticked in event number ``since`` is called now: one name after a rename or merge, several
    after a split (the log can't say which part a post belongs to), none after a drop."""
    names = {name}
    for event in log.events[since + 1:]:
        if event["kind"] == "theme_changed" and event["name"] in names:
            names = (names - {event["name"]}) | set(event["into"])
    return names


def tally(log: Log) -> tuple[int, dict[str, dict[str, list[str]]]]:
    """(items read, {current theme: {"shows" | "against" | "split": [post ids]}}), from each post's last reading.
    A post ticked before its theme was split is under "split" for every part, not counted for any."""
    last: dict[str, tuple[int, dict]] = {}
    for n, event in enumerate(log.events):
        if event["kind"] == "read":
            last[event["post_id"]] = (n, event)
        elif event["kind"] == "reopened":
            last.pop(event["post_id"], None)
    found = {theme: {"shows": [], "against": [], "split": []} for theme in themes(log)}
    for post_id, (n, event) in last.items():
        for ticked, kind in ((event["themes"], "shows"), (event["against"], "against")):
            placed = {(new, "split" if len(names) > 1 else kind) for t in ticked for names in [current_names(log, t, n)] for new in names}
            for theme, where in placed:
                if theme in found:
                    found[theme][where].append(post_id)
    return len(last), found


def summary(log: Log, items: list[dict]) -> str:
    """themes.md: what each theme rests on, with the posts to go back to."""
    by_id, meanings = {i["post_id"]: i for i in items}, themes(log)
    read, found = tally(log)
    readers = sorted({e.get("by", "a person") for e in log.of("read")})
    lines = ["# Themes from the first reading", "", "Private: post ids lead back to authors. Keep out of Git.", "",
             f"{read} items read by {' and '.join(readers) or 'nobody yet'}, {len(meanings)} themes.", ""]
    for theme, posts in sorted(found.items(), key=lambda t: -len(t[1]["shows"])):
        lines += [f"## {theme}", "", meanings[theme] or "(no meaning written yet)", "",
                  f"- Shown by {len(posts['shows'])}, against it {len(posts['against'])}"]
        if posts["split"]:
            lines.append(f"- To sort again: {len(posts['split'])} posts were ticked before this theme was split, and are in neither count")
        for key, values in (("level", LEVELS), ("period", PERIODS)):
            counts = Counter(by_id[p][key] for p in posts["shows"] if p in by_id)
            lines.append(f"- By {'posting level' if key == 'level' else key}: " + ", ".join(f"{v}: {counts[v]}" for v in values))
        for title, kind in (("Shows it", "shows"), ("Goes against it", "against"), ("To sort again", "split")):
            if posts[kind]:
                lines.append(f"- {title}: {', '.join(posts[kind])}")
        lines.append("")
    lines += ["## History", ""]
    for event in log.events:
        if event["kind"] == "theme_added":
            lines.append(f"- {event['at']}: added \"{event['name']}\"")
        elif event["kind"] == "theme_changed":
            into = " and ".join(f'"{t}"' for t in event["into"])
            lines.append(f"- {event['at']}: \"{event['name']}\" " + (f"became {into}" if into else "was dropped") + f". Why: {event['reason']}")
    if notes := [(e["post_id"], e["note"]) for e in log.of("read") if e.get("note")]:
        lines += ["", "## Notes", ""] + [f"- {post_id}: {note}" for post_id, note in dict(notes).items()]
    return "\n".join(lines) + "\n"


def skeleton(log: Log) -> str:
    """codebook_themes.toml: a [[label]] per theme, with TODO wherever something still has to be written."""
    text = lambda value: json.dumps(value, ensure_ascii=False)  # noqa: E731  a JSON string is a valid TOML one
    group, written = {}, {}
    for event in log.events:  # the model's log gives each theme a group, which a renamed one keeps
        if event["kind"] == "theme_added" and event.get("group"):
            group[event["name"]] = event["group"]
            written[event["name"]] = event
        elif event["kind"] == "theme_changed":
            for new in event["into"]:
                group.setdefault(new, group.get(event["name"]))
    entries = [f'[[label]]\nname = {text(name)}\ngroup = {text(group.get(name) or "TODO: theme or daily impact")}\n'
               f'means = {text(means or "TODO")}\nnot = {text(written.get(name, {}).get("not") or "TODO, or remove this line")}\n'
               f'example = {text(written.get(name, {}).get("example") or "TODO: invent one")}\n'
               for name, means in themes(log).items()]
    return "# Themes from the first reading, to finish and add to the codebook. Invent every example.\n\n" + "\n".join(entries)


def write_notes(reading: Path, log_path: Path | None = None) -> tuple[int, int, Path]:
    """Write both files; returns (items read, themes, the log used). A skeleton that may have been worked on is never overwritten."""
    log_path = log_path or find_log(reading)
    if not log_path.exists():
        sys.exit(f"{log_path} doesn't exist")
    if (reading / "codebook_themes.toml").exists():
        sys.exit(f"{reading / 'codebook_themes.toml'} exists and may have been edited: move it away first")
    items = [json.loads(line) for line in (reading / "items.jsonl").read_text(encoding="utf-8").splitlines()]
    log = Log(log_path)
    (reading / "themes.md").write_text(summary(log, items), encoding="utf-8")
    (reading / "codebook_themes.toml").write_text(skeleton(log), encoding="utf-8")
    return tally(log)[0], len(themes(log)), log_path


# ── Checking a codebook ──────────────────────────────────────────────────────

def _runs(text: str) -> set[tuple[str, ...]]:
    """Every run of SHARED_WORDS words, ignoring case, punctuation and the apostrophe's shape."""
    words = _WORD.findall(re.sub(r"['’‘]", "", text.lower()))
    return {tuple(words[i:i + SHARED_WORDS]) for i in range(len(words) - SHARED_WORDS + 1)}


def examples_in_corpus(labels: list[dict], conn: sqlite3.Connection) -> list[str]:
    """Names of the labels whose example shares SHARED_WORDS words in a row with any post."""
    wanted: dict[tuple[str, ...], set[str]] = {}
    for label in labels:
        for run in _runs(str(label.get("example") or "")):
            wanted.setdefault(run, set()).add(str(label.get("name")))
    found: set[str] = set()
    if wanted:
        for title, body in conn.execute("SELECT title, body_text FROM posts"):
            for run in (_runs(title or "") | _runs(body or "")) & wanted.keys():
                found |= wanted[run]
    return sorted(found)


def problems(codebook: Path, db: Path) -> list[str]:
    """What stops this codebook being approved; [] when nothing does."""
    try:
        book = tomllib.loads(codebook.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        return [f"not valid TOML: {e}"]
    labels, effects = book.get("label") or [], book.get("effect") or []
    out = []
    for kind, entries, needed in (("label", labels, ("name", "group", "means", "example")), ("effect", effects, ("name", "means"))):
        for n, entry in enumerate(entries, 1):
            name = f'{kind} "{entry["name"]}"' if str(entry.get("name") or "").strip() else f"{kind} number {n}"
            out += [f"{name} has no {key}" for key in needed if not str(entry.get(key) or "").strip()]
            out += [f'{name}: "{key}" still says TODO' for key, value in entry.items() if "TODO" in str(value)]
            if "|" in str(entry.get("name") or ""):
                out.append(f"{name}: a name can't contain |, which separates a name from its meaning")
    names = Counter(str(e.get("name") or "").strip().lower() for e in labels + effects)  # effects are compared in lower case
    out += [f'the name "{name}" is used {n} times' for name, n in names.items() if name and n > 1]
    groups = {l.get("name"): l.get("group") for l in labels}
    out += [f'the status label "{s}" is missing or not in the group "status"' for s in (HAS, SUSPECTS, NOT) if groups.get(s) != "status"]
    out += [f'"{l}" is in the group "status", which only the three status labels may be' for l, g in groups.items() if g == "status" and l not in (HAS, SUSPECTS, NOT)]
    out += [f'no label is in the group "{g}"' for g in CDS_GROUPS if g not in groups.values()]
    out += [f'the [[effect]] "{e}" is missing' for e in EFFECTS if e not in {x.get("name") for x in effects}]
    with read_only(db) as conn:
        out += [f'label "{name}": its example shares {SHARED_WORDS} or more words in a row with a post. Write another'
                for name in examples_in_corpus(labels, conn)]
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    n = sub.add_parser("notes")
    n.add_argument("--reading", required=True, type=Path)
    n.add_argument("--log", type=Path, help="Default: log.jsonl in the reading folder if present, else log_sol.jsonl")
    c = sub.add_parser("check")
    c.add_argument("--codebook", required=True, type=Path)
    c.add_argument("--db", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "notes":
        read, count, used = write_notes(args.reading, args.log)
        print(f"{read} items read, {count} themes, from {used.name}. Wrote themes.md and codebook_themes.toml in {args.reading}")
        return
    found = problems(args.codebook, args.db)
    print("\n".join(found) if found else "Ready for approval")
    sys.exit(bool(found))


if __name__ == "__main__":
    main()
