"""Eli codes the pilot: one question at a time, never showing what the model said.

    uv run python studies/sct/coding_page.py --dir data/sct/pilot --codebook <codebook> --what posts
    ... --what authors     everything one author wrote, then one answer per author
    ... --what again       100 of the posts once more, each at least 14 days after it was first coded

Answers are appended to codes.jsonl.
"""
import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from authors import CDS_GROUPS, DRUGS, NOT_STATED, load_codebook
from local_page import Log, esc, post_block, serve, ticks

AGAIN, AGAIN_AFTER = 100, timedelta(days=14)
RESULTS = {"improved": "It helped", "worsened": "It made them worse", "mixed": "Some better, some worse, or only sometimes",
           "no change": "It did nothing for them", "no CDS symptom": "They don't say what it did for CDS symptoms",
           "combination only": "It helped only together with another drug", "after stopping only": "Things only got worse after stopping",
           "not credited": "Something changed, but it isn't clear this drug did it"}


def radios(name: str, options: list[tuple[str, str]]) -> str:
    return "".join(f'<label class="tick"><input type="radio" name="{esc(name)}" value="{esc(value)}" required> {esc(text)}</label>' for value, text in options)


def queue(items: list[dict], people: list[dict], log: Log, what: str, now: datetime) -> list[tuple[str, dict]]:
    """(key, item) still to do. "again" is a fixed random 100 of the coded posts, held back until 14 days have passed."""
    if what == "authors":
        done = {e["author"] for e in log.of("author")}
        return [(f"author-{p['author']}", p) for p in people if p["author"] not in done]
    coded = {}
    for e in log.of("coded"):
        coded.setdefault(e["post_id"], datetime.fromisoformat(e["at"]))
    if what == "posts":
        return [(i["post_id"], i) for i in items if i["post_id"] not in coded]
    done = {e["post_id"] for e in log.of("recoded")}
    chosen = random.Random(1).sample(items, min(AGAIN, len(items)))
    return [(i["post_id"], i) for i in chosen if i["post_id"] not in done and i["post_id"] in coded and now - coded[i["post_id"]] >= AGAIN_AFTER]


def make_app(items: list[dict], people: list[dict], log: Log, groups: dict[str, str], means: dict[str, str], what: str, clock=lambda: datetime.now(timezone.utc)):
    kind = {"posts": "coded", "authors": "author", "again": "recoded"}[what]
    by_group: dict[str, list[tuple[str, str]]] = {}
    for label, group in groups.items():
        by_group.setdefault(group, []).append((label, means[label]))
    symptom_groups = [g for g in by_group if g in (*CDS_GROUPS, "other symptom")]
    others = [g for g in by_group if g != "status" and g not in symptom_groups]
    draft: dict = {}

    def steps() -> list[str]:
        return ["status", "symptoms", *(["themes"] if others else []), "drugs", *(f"result:{d}" for d in draft.get("drugs", []))]

    def finish(key: str, item: dict) -> None:
        took = {d: draft["results"][d] for d in draft.get("drugs", [])}
        labels = draft.get("symptoms", []) + draft.get("themes", [])
        if what == "authors":
            log.add(kind, author=item["author"], status=draft.get("status", NOT_STATED), labels=labels, took=took)
        else:
            status = draft.get("status", NOT_STATED)
            log.add(kind, post_id=key, labels=labels + ([status] if status != NOT_STATED else []), took=took)
        draft.clear()

    def app(path: str, form: dict) -> tuple[str, str]:
        todo = queue(items, people, log, what, clock())
        if not todo:
            waiting = what == "again" and len(log.of("recoded")) < min(AGAIN, len(items))
            return "", "<h1>Not yet</h1><p>These come back 14 days after you first coded them.</p>" if waiting else "<h1>All done</h1><p>Tell Claude you're finished.</p>"
        key, item = todo[0]
        if draft.get("key") != key:
            draft.clear()
            draft.update(key=key, at=0, results={})
        step = steps()[draft["at"]]
        if form:
            if form.get("key") != [key] or form.get("step") != [step]:  # a stale tab or a double click
                return "", ""
            if "back" in form:
                draft["at"] = max(0, draft["at"] - 1)
            elif "nothing" in form:
                draft.update(status=NOT_STATED, symptoms=[], themes=[], drugs=[])
                finish(key, item)
            else:
                answers = form.get("answer", [])
                if step == "status":
                    draft["status"] = answers[0]
                elif step.startswith("result:"):
                    draft["results"][step[7:]] = answers[0]
                else:
                    draft[step] = answers
                draft["at"] += 1
                if draft["at"] == len(steps()):
                    finish(key, item)
            return "", ""
        if step == "status":
            question = "Do they say they have CDS (SCT)?"
            body = radios("answer", [(label, means[label]) for label, _ in by_group["status"]] + [(NOT_STATED, "They don't say")])
        elif step in ("symptoms", "themes"):
            question = "Which of these do they say about themselves?"
            body = "".join(f"<h1>{esc(g)}</h1>{ticks('answer', by_group[g], draft.get(step, []))}" for g in (symptom_groups if step == "symptoms" else others))
        elif step == "drugs":
            question = "Which of these have they taken?"
            body = ticks("answer", [(d, "") for d in DRUGS], draft.get("drugs", []))
        else:
            question = f"What did {step[7:]} do for their CDS symptoms?"
            body = radios("answer", list(RESULTS.items()))
        shown = (post_block(item["text"], item["replying_to"]) if what != "authors"
                 else "".join(f"<p class='hint'>{n} of {len(item['posts'])}</p>{post_block(p['text'], p['replying_to'])}" for n, p in enumerate(item["posts"], 1)))
        skip = ' <button name="nothing" value="1" formnovalidate>Nothing about them here</button>' if draft["at"] == 0 else ' <button name="back" value="1" formnovalidate>Back</button>'
        return f"<b>{len(todo)} left</b>", f"""{shown}<form><h1>{esc(question)}</h1>{body}
            <input type="hidden" name="key" value="{esc(key)}"><input type="hidden" name="step" value="{esc(step)}">
            <p><button>Next</button>{skip}</p></form>"""

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--codebook", required=True, type=Path)
    parser.add_argument("--what", choices=("posts", "authors", "again"), default="posts")
    parser.add_argument("--port", type=int, default=8322)
    args = parser.parse_args()
    items, people = ([json.loads(line) for line in (args.dir / name).read_text().splitlines()] for name in ("items.jsonl", "authors.jsonl"))
    serve(make_app(items, people, Log(args.dir / "codes.jsonl"), *load_codebook(args.codebook), args.what), args.port, "r/SCT coding")


if __name__ == "__main__":
    main()
