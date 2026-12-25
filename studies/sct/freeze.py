"""Record exactly what the study runs with, and check later that nothing changed.

    freeze.py write  --codebook <codebook.toml> --db <corpus> --out data/sct/freeze.json
    freeze.py verify --codebook <codebook.toml> --manifest data/sct/freeze.json

``write`` prints one hash that stands for everything in the manifest. Eli can time-stamp it wherever they like:
this script sends nothing anywhere. It refuses a checkout with uncommitted changes and a codebook that
codebook_tools.py check would not pass.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import run_extraction
from authors import DRUGS, effect_domains
from codebook_tools import problems
from pipeline.labels import load_codebook
from pipeline.report_context import DEFAULT_PARENT_CHARS, DEFAULT_SOLO_ABOVE_CHARS
from prompts import intervention_config
from prompts.demographic_prompt import BATCH_DEMOGRAPHICS_PROMPT, POST_DEMOGRAPHICS_PROMPT
from prompts.effects_config import effects_system_prompt
from prompts.labels_config import labels_system_prompt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUBREDDIT = "SCT"  # users.source_subreddit in the corpus, which the treatment prompt names
FILES = ("uv.lock", "schema.sql", "drug_files/*methylphenidate.txt", "drug_files/atomoxetine.txt", "drug_files/lisdexamfetamine.txt",
         "studies/sct/*.py", "src/**/*.py", "variable_extraction/patientpunk/*.py")


def _sha(data: str | bytes) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def _run(*command: str) -> str:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def _names(drug: str) -> list[str]:
    return [line.strip().lower() for line in (ROOT / "drug_files" / f"{drug}.txt").read_text(encoding="utf-8").splitlines() if line.strip()]


def prompts(codebook: Path) -> dict[str, str]:
    """Every fixed extraction prompt as the model gets it when run_extraction.py runs the study."""
    domains = [line.strip().lower() for line in effect_domains(codebook).splitlines()]
    out = {"demographics, one post": POST_DEMOGRAPHICS_PROMPT, "demographics, batch": BATCH_DEMOGRAPHICS_PROMPT,
           "labels": labels_system_prompt(load_codebook(codebook)), "treatment prefilter": intervention_config.PREFILTER_PROMPT}
    for drug in DRUGS:
        aliases = [a for a in dict.fromkeys(_names(drug)) if a != drug]
        excluded = _names("dexmethylphenidate")[:1] if drug == "methylphenidate" else []
        out[f"{drug} reports"] = intervention_config.system_prompt(drug, sorted(aliases), SUBREDDIT)
        out[f"{drug} effects"] = effects_system_prompt(drug, aliases, excluded, domains)
    return out


def _setting(script: str, pattern: str) -> str:
    """A setting a script fixes inside its code. Read from the source: importing ask_model.py would change this process's settings."""
    match = re.search(pattern, (HERE / script).read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        sys.exit(f"{script} no longer sets what freeze.py looks for: {pattern}")
    return match[1]


def settings() -> dict:
    """The models, how hard each thinks, and how posts are sent."""
    return {"provider": _setting("run_extraction.py", r'"LLM_PROVIDER": "([^"]+)"'),
            "extraction_model": run_extraction.EXTRACTION_MODEL,
            "extraction_effort": _setting("run_extraction.py", r'"CODEX_EFFORT": "([^"]+)"'),
            "extraction_batch_size": int(run_extraction.BATCH), "label_effort": run_extraction.LABEL_EFFORT,
            "label_batch_size": int(run_extraction.LABEL_BATCH), "label_passes": int(run_extraction.LABEL_PASSES), "effects_model": run_extraction.EFFECTS_MODEL,
            "effects_effort": run_extraction.EFFECTS_EFFORT, "effects_batch_size": int(run_extraction.EFFECTS_BATCH),
            "coding_model": _setting("ask_model.py", r'^MODEL = "([^"]+)"'),
            "coding_effort": os.environ.get("ASK_EFFORT") or _setting("ask_model.py", r'"ASK_EFFORT", "([^"]+)"'),
            "drug_check_model": _setting("ask_model.py", r'^CHECK_MODEL = "([^"]+)"'),
            "coding_batch_size": int(_setting("ask_model.py", r"^POSTS_PER_CALL = (\d+)")),
            "parent_chars": DEFAULT_PARENT_CHARS, "solo_above_chars": DEFAULT_SOLO_ABOVE_CHARS, "codex": _run("codex", "--version")}


def frozen(codebook: Path) -> dict[str, dict]:
    """Everything that must stay the same between the pilot and the full run."""
    paths = sorted({p for pattern in FILES for p in ROOT.glob(pattern)})
    return {"codebook": {"sha256": _sha(codebook.read_bytes())}, "settings": settings(),
            "prompts": {name: _sha(text) for name, text in prompts(codebook).items()},
            "files": {str(p.relative_to(ROOT)): _sha(p.read_bytes()) for p in paths}}


def combined(what: dict) -> str:
    """The one hash to time-stamp: of the frozen contents, not of when or from which commit they were recorded."""
    return _sha(json.dumps(what, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def differences(before: dict, now: dict) -> list[str]:
    out = []
    for part in sorted(before.keys() | now.keys()):
        old, new = before.get(part, {}), now.get(part, {})
        for key in sorted(old.keys() | new.keys()):
            if old.get(key) != new.get(key):
                state = "added" if key not in old else "removed" if key not in new else "changed"
                detail = f" from {old[key]} to {new[key]}" if part == "settings" and state == "changed" else ""
                out.append(f"{part}: {key} {state}{detail}")
    return out


def write(codebook: Path, db: Path, out: Path) -> dict:
    if out.exists():
        sys.exit(f"{out} exists: a freeze is never overwritten. Give a new --out for a new freeze")
    if dirty := _run("git", "status", "--porcelain"):
        sys.exit(f"The checkout has uncommitted changes. Commit them first:\n{dirty}")
    if found := problems(codebook, db):
        sys.exit("The codebook isn't ready:\n" + "\n".join(found))
    what = frozen(codebook)
    manifest = {"written_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": _run("git", "rev-parse", "HEAD"),
                "clean_tree": True, "combined_sha256": combined(what), "frozen": what}
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def verify(codebook: Path, manifest: Path) -> list[str]:
    """What differs from the manifest; [] when nothing does."""
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    out = [] if combined(saved["frozen"]) == saved["combined_sha256"] else ["the manifest itself was edited: its hash doesn't match its contents"]
    return out + differences(saved["frozen"], frozen(codebook))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--codebook", required=True, type=Path)
    w.add_argument("--db", required=True, type=Path, help="The corpus, to check that no example comes from a post")
    w.add_argument("--out", required=True, type=Path)
    v = sub.add_parser("verify")
    v.add_argument("--codebook", required=True, type=Path)
    v.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "write":
        manifest = write(args.codebook, args.db, args.out)
        print(f"Wrote {args.out}, from commit {manifest['commit']}\nTime-stamp this hash: {manifest['combined_sha256']}")
        return
    saved = json.loads(args.manifest.read_text(encoding="utf-8"))
    if (commit := _run("git", "rev-parse", "HEAD")) != saved["commit"]:
        print(f"Note: now on commit {commit[:10]}, frozen on {saved['commit'][:10]}. Only the differences below matter.")
    found = verify(args.codebook, args.manifest)
    print("\n".join(found) if found else f"Nothing changed. {saved['combined_sha256']}")
    sys.exit(bool(found))


if __name__ == "__main__":
    main()
