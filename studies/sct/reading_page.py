"""Eli's first reading: write down expectations, then read items one at a time and tick or add themes.

    uv run python studies/sct/reading_page.py --dir data/sct/reading

Reads items.jsonl (draw_reading.py) and appends every action to log.jsonl, which is the dated theme log
the plan asks for. Stops asking after 100 items plus two batches of 25 in a row with no new theme.
"""
import argparse
import json
from pathlib import Path

from local_page import Log, esc, post_block, serve, ticks

FIRST, BATCH, DRY_BATCHES = 100, 25, 2


def themes(log: Log) -> dict[str, str]:
    """{theme: what it means} after every rename, merge, split and drop, in the order they were added."""
    current: dict[str, str] = {}
    for e in log.events:
        if e["kind"] == "theme_added":
            current.setdefault(e["name"], e.get("means", ""))
        elif e["kind"] == "theme_changed":
            means = current.pop(e["name"], "")
            for new in e["into"]:
                current.setdefault(new, means)
    return current


def add_themes(log: Log, text: str, post_id: str | None) -> list[str]:
    """Log each "name: meaning" line not already a theme; returns the names."""
    names = []
    for line in filter(None, map(str.strip, text.splitlines())):
        name, _, means = (part.strip() for part in line.partition(":"))
        name = next((t for t in themes(log) if t.lower() == name.lower()), name)
        if name not in themes(log):
            log.add("theme_added", name=name, means=means, post_id=post_id)
        names.append(name)
    return names


def finished(order: list[str], log: Log) -> bool:
    """Whether 100 items and then two batches of 25 in a row, with nothing new, have been read."""
    read = {e["post_id"] for e in log.of("read")}
    done = next((n for n, post_id in enumerate(order) if post_id not in read), len(order))
    new = {e["post_id"] for e in log.of("theme_added")}
    dry, end = 0, FIRST + BATCH
    while end <= done and dry < DRY_BATCHES:
        dry = 0 if new & set(order[end - BATCH:end]) else dry + 1
        end += BATCH
    return dry >= DRY_BATCHES


def make_app(items: list[dict], log: Log):
    order = [i["post_id"] for i in items]
    by_id = {i["post_id"]: i for i in items}

    def save(path: str, form: dict) -> None:
        value = lambda key: (form.get(key) or [""])[0].strip()  # noqa: E731
        if path == "/themes":
            if value("name") in themes(log) and value("reason"):
                log.add("theme_changed", name=value("name"), into=[t.strip() for t in value("into").splitlines() if t.strip()],
                        reason=value("reason"))
        elif form.get("expectations"):
            log.add("expectations", text=value("expectations"))
        elif value("undo"):
            at = order.index(current()) if current() else len(order)
            if at:
                log.add("reopened", post_id=order[at - 1])
        elif value("post_id") in by_id:
            post_id = value("post_id")
            ticked = form.get("theme", []) + add_themes(log, value("new"), post_id)
            log.add("read", post_id=post_id, themes=list(dict.fromkeys(ticked)), against=form.get("against", []), note=value("note"))

    def current() -> str | None:
        read = {}
        for e in log.events:
            if e["kind"] in ("read", "reopened"):
                read[e["post_id"]] = e["kind"] == "read"
        return next((p for p in order if not read.get(p)), None)

    def app(path: str, form: dict) -> tuple[str, str]:
        if form:
            save(path, form)
            return "", ""
        if path == "/themes":
            options = "".join(f"<option>{esc(t)}</option>" for t in themes(log))
            rows = "".join(f"<li><b>{esc(t)}</b> {esc(m)}</li>" for t, m in themes(log).items())
            return '<a href="/">Back to reading</a>', f"""<h1>Themes so far</h1><ul>{rows}</ul><h1>Change one</h1><form>
                <select name="name">{options}</select><p class="hint">What it becomes, one per line. One name renames it or merges it
                into that theme, several split it, and nothing drops it.</p><textarea name="into" rows="3"></textarea>
                <p class="hint">Why (needed)</p><input type="text" name="reason" required><p><button>Save</button></p>
                <input type="hidden" name="stay" value="1"></form>"""
        if not log.of("expectations"):
            return "", """<h1>Before you read anything</h1><p>What do you expect to find? What will members say it feels like, how it
                affects them, and what helps? Rough notes are fine. This is kept so the write-up can show what surprised you.</p>
                <form><textarea name="expectations" rows="12" required></textarea><p><button>Save and start reading</button></p></form>"""
        post_id = current()
        if post_id is None or finished(order, log):
            return '<a href="/themes">Themes</a>', "<h1>Done reading</h1><p>No new theme in two batches in a row, or nothing left to read. Tell Claude you're finished.</p>"
        item, n = by_id[post_id], order.index(post_id) + 1
        before = next((e for e in reversed(log.of("read")) if e["post_id"] == post_id), {"themes": [], "against": [], "note": ""})
        goal = f"{n} of {FIRST}" if n <= FIRST else f"extra batch {(n - FIRST - 1) // BATCH + 1}, item {(n - FIRST - 1) % BATCH + 1} of {BATCH}"
        options = list(themes(log).items())
        contra = f'<details><summary>It goes against a theme</summary>{ticks("against", options, before["against"])}</details>' if options else ""
        undo = '<form><button name="undo" value="1">Back to the last one</button></form>' if log.of("read") else ""
        return f'<b>{goal}</b><a href="/themes">Themes ({len(options)})</a>', f"""{post_block(item["text"], item["replying_to"])}
            <form><h1>What does this say about living with it?</h1>{ticks("theme", options, before["themes"])}
            <p class="hint">New themes, one per line. You can add what it means after a colon. Leave everything empty if nothing fits.</p>
            <textarea name="new" rows="2"></textarea>{contra}
            <details><summary>Add a note</summary><textarea name="note" rows="3">{esc(before["note"])}</textarea></details>
            <input type="hidden" name="post_id" value="{esc(post_id)}"><p><button>Next</button></p></form>{undo}"""

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8321)
    args = parser.parse_args()
    items = [json.loads(line) for line in (args.dir / "items.jsonl").read_text().splitlines()]
    serve(make_app(items, Log(args.dir / "log.jsonl")), args.port, "r/SCT reading")


if __name__ == "__main__":
    main()
