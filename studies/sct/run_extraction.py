"""Run every extraction step of the study on one database, through Codex.

    uv run python studies/sct/run_extraction.py --db <copy of the corpus> --codebook <codebook.toml> --work <folder>

Steps: demographics and conditions, codebook labels, then treatment reports and effects for each of the three
drugs. Stops at the first failure or usage limit. Replies are cached in <work>/cache, so the same command picks
up where it stopped. The database is written to: give it a copy, never the loaded corpus.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import sct_data
from authors import DRUGS, effect_domains

ROOT = Path(__file__).resolve().parents[2]
BATCH = "20"
# Medium effort gets too many labels wrong, and one pass misses many. Seven posts per call is Eli's compromise between cost
# and missed labels: 5 found more than 10 in tuning, and 7 itself was not compared.
LABEL_EFFORT, LABEL_BATCH, LABEL_PASSES = "high", "7", "2"
EXTRACTION_MODEL = "gpt-6-luna"
EFFECTS_MODEL, EFFECTS_EFFORT, EFFECTS_BATCH = "gpt-6.1-terra", "medium", "10"  # gpt-6-luna misses a quarter of the drug effects


def commands(db: Path, codebook: Path, work: Path) -> list[tuple[str, list[str]]]:
    steps = [("demographics", ["src/extract_demographics_conditions.py", "--db", db, "--batch-size", BATCH]),
             ("labels", ["src/run_labels_pipeline.py", "--db", db, "--codebook", codebook, "--batch-size", LABEL_BATCH, "--passes", LABEL_PASSES])]
    for drug in DRUGS:  # no prefilter: in the second pilot it lost most of the drug uses that were missed
        exclude = ["--drug-exclude-file", "drug_files/dexmethylphenidate.txt"] if drug == "methylphenidate" else []
        steps.append((f"{drug} reports", ["src/run_sentiment_pipeline.py", "--db", db, "--output-dir", work / drug,
                                          "--drug-file", f"drug_files/{drug}.txt", *exclude, "--personal-use-only", "--skip-prefilter", "--workers", "8"]))
        steps.append((f"{drug} effects", ["src/run_effects_pipeline.py", "--db", db, "--drug", drug, "--batch-size", EFFECTS_BATCH,
                                          "--domains-file", work / "effect_domains.txt"]))
    return steps


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--codebook", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--only", nargs="*", help="Run only steps whose name contains one of these; the check that everything was read is skipped")
    args = parser.parse_args()
    db, codebook, work = (p.resolve() for p in (args.db, args.codebook, args.work))
    work.mkdir(parents=True, exist_ok=True)
    (work / "effect_domains.txt").write_text(effect_domains(codebook), encoding="utf-8")
    env = os.environ | {"LLM_PROVIDER": "codex", "MODEL_FAST": EXTRACTION_MODEL, "MODEL_STRONG": EXTRACTION_MODEL, "CODEX_EFFORT": "medium",
                        "LLM_CACHE": "1", "LLM_CACHE_DIR": str(work / "cache")}
    for name, command in commands(db, codebook, work):
        if args.only and not any(part in name for part in args.only):
            continue
        started = time.time()
        step_env = env | ({"MODEL_FAST": EFFECTS_MODEL, "MODEL_STRONG": EFFECTS_MODEL, "CODEX_EFFORT": EFFECTS_EFFORT} if "effects" in name
                          else {"CODEX_EFFORT": LABEL_EFFORT} if name == "labels" else {})
        with open(work / f"{name.replace(' ', '_')}.log", "a", encoding="utf-8") as log:
            code = subprocess.run([sys.executable, *map(str, command)], cwd=ROOT, env=step_env, stdout=log, stderr=log).returncode
        print(f"{name}: {'done' if code == 0 else f'FAILED ({code}), see {log.name}'} in {time.time() - started:.0f}s", flush=True)
        if code:
            sys.exit(code)
    if not args.only:
        with sct_data.read_only(db) as conn:
            sct_data.require_complete(conn, DRUGS)  # a post nobody read must not pass for one that says nothing
        print("every post and report has been read")


if __name__ == "__main__":
    main()
