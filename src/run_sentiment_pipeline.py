#!/usr/bin/env python3
"""
run_sentiment_pipeline.py — Run the full drug sentiment database pipeline.

Steps:
  1. extract      — Extract drug mentions from posts → tagged_mentions.json
  2. canonicalize — Normalize synonyms, populate treatment table (with aliases)
  3. classify     — Classify sentiment for each entry×drug → treatment_reports table

Usage:
    python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs
    python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs --skip-canonicalize
    python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs --limit 50
"""
import argparse
import hashlib
import inspect
import sys
from pathlib import Path

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from utilities.db import ReportWriter, upsert_treatments
from utilities import PipelineConfig, TAGGED_MENTIONS, get_client, get_git_commit, log, MODEL_FAST, MODEL_STRONG
from pipeline.extract import run_extraction
from pipeline.canonicalize import run_canonicalization
from pipeline.classify import run_classification
from prompts.intervention_config import PREFILTER_PROMPT, system_prompt



def _banner(label: str) -> None:
    log.info(f"\n{'═' * 60}")
    log.info(f"  STEP: {label}")
    log.info(f"{'═' * 60}\n")


def run_pipeline(config: PipelineConfig, *, skip_extract: bool = False, skip_canonicalize: bool = False, skip_prefilter: bool = False) -> None:
    """Run the full pipeline programmatically given a PipelineConfig."""
    import json

    if not skip_extract:
        _banner("EXTRACT")
        run_extraction(config)
    else:
        log.info("Skipping extraction (using existing tagged_mentions.json)")

    if not skip_canonicalize:
        _banner("CANONICALIZE")
        run_canonicalization(config)
    else:
        tagged = json.loads(config.path(TAGGED_MENTIONS).read_text(encoding="utf-8"))
        all_drugs = {d for e in tagged for d in e.get("drugs_direct", []) + e.get("drugs_context", []) if d.strip()}
        count = upsert_treatments(config.db_path, all_drugs)
        log.info(f"{count} treatments in database (no aliases).")

    run_config = {
        "models": {"fast": MODEL_FAST, "strong": MODEL_STRONG},
        "limit": config.limit,
        "reclassify": config.reclassify,
        "skip_canonicalize": skip_canonicalize,
        "output_dir": str(config.output_dir),
        "drug": config.drug,
        "drug_excluded_aliases": config.drug_excluded_aliases or [],
        # The excluded compound's canonical name: the first line of --drug-exclude-file, by the drug_files
        # convention. The dose and effects steps inherit this for their prompts, not the spelling list.
        "drug_excluded_compounds": (config.drug_excluded_aliases or [])[:1],
        "max_upstream_depth": config.max_upstream_depth,
        "max_upstream_chars": config.max_upstream_chars,
        "workers": config.workers,
        # The classify prompts are rendered per drug, so this hashes their SOURCE (the prefilter text plus
        # system_prompt's code), not a rendered prompt like the dose and effects runs' prompt_sha256.
        "prompt_source_sha256": hashlib.sha256((PREFILTER_PROMPT + "\n" + inspect.getsource(system_prompt)).encode()).hexdigest(),
    }

    _banner("CLASSIFY")
    with ReportWriter(config.db_path, run_config=run_config, commit_hash=get_git_commit()) as writer:
        log.info(f"Extraction run {writer.run_id}")
        run_classification(config, writer=writer, skip_prefilter=skip_prefilter)

    log.info(f"\n{'═' * 60}")
    log.info("  PIPELINE COMPLETE")
    log.info(f"{'═' * 60}\n")


def _upstream_depth(value: str) -> int | None:
    """CLI value for --max-upstream-depth: a non-negative int, or 'unlimited' for no cap (None)."""
    if value.strip().lower() in ("unlimited", "none", "inf"):
        return None
    depth = int(value)
    if depth < 0:
        raise argparse.ArgumentTypeError("max upstream depth must be non-negative or 'unlimited'")
    return depth


def main():
    parser = argparse.ArgumentParser(description="Run drug mention database pipeline")
    parser.add_argument("--db", required=True, help="Path to SQLite database (must have posts imported)")
    parser.add_argument("--output-dir", required=True, help="Directory for output files")
    parser.add_argument("--limit", type=int, default=0, help="Limit posts processed")
    parser.add_argument("--reclassify", action="store_true", help="Re-run classification for all pairs, even those already in the database")
    parser.add_argument("--skip-extract", action="store_true", help="Skip extraction step (use existing tagged_mentions.json)")
    parser.add_argument("--skip-canonicalize", action="store_true", help="Skip canonicalization step")
    parser.add_argument("--skip-prefilter", action="store_true", help="Skip the fast-model prefilter; send all pairs to the strong model")
    parser.add_argument("--max-upstream-chars", type=int, default=None, help="Truncate upstream comment text to N chars (default: unlimited)")
    parser.add_argument("--max-upstream-depth", type=_upstream_depth, default=1, help="How many reply hops inherit the drug from a parent that names it: 0 = only posts that name it, 1 = also their direct replies (default), or 'unlimited'. Parent text is shown regardless; see --max-upstream-chars.")
    drug_group = parser.add_mutually_exclusive_group()
    drug_group.add_argument("--drug", type=str, default=None, help="Restrict canonicalize + classify to a single target drug and its synonyms. Extract still runs on full corpus.")
    drug_group.add_argument("--drug-file", type=str, default=None, help="Text file of drug + aliases, one per line, first line canonical. Skips the LLM alias lookup.")
    parser.add_argument(
        "--drug-exclude-file",
        type=str,
        default=None,
        help=(
            "Optional aliases for enclosing compounds that must not count as target "
            "mentions, one per line. For example, exclude 4'-DMA-7,8-DHF from a "
            "7,8-DHF run while retaining texts that name both separately."
        ),
    )
    parser.add_argument(
        "--workers", type=int, default=20,
        help="Parallel workers for extract/classify (default: 20, use 1 for sequential). "
             "Higher values may hit provider rate limits; "
             "drop to 3-4 if you see 30s+ stalls between log lines.",
    )
    args = parser.parse_args()
    from utilities.provenance import writes

    writes(Path(args.db))  # this command goes into the database's provenance YAML

    # --drug-file: a hand-curated alias list, first non-blank line is the
    # canonical target. Validate aggressively so an empty / unreadable file
    # doesn't silently disable targeting and fall back to a full-corpus run.
    drug = args.drug
    drug_aliases = None
    if args.drug_file:
        drug_file_path = Path(args.drug_file)
        try:
            raw_lines = drug_file_path.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            parser.error(f"cannot read --drug-file {drug_file_path}: {e}")
        # Strip whitespace, drop blank lines, de-dup while preserving order.
        seen: set[str] = set()
        drug_aliases = []
        for line in raw_lines:
            s = line.strip()
            if s and s not in seen:
                seen.add(s)
                drug_aliases.append(s)
        if not drug_aliases:
            parser.error(
                f"--drug-file {drug_file_path} contains no non-blank lines; "
                "it must contain at least the canonical drug name on the first line."
            )
        drug = drug_aliases[0]

    drug_excluded_aliases = None
    if args.drug_exclude_file:
        if not drug:
            parser.error("--drug-exclude-file requires --drug or --drug-file")
        exclude_file_path = Path(args.drug_exclude_file)
        raw_exclusions = exclude_file_path.read_text(encoding="utf-8").splitlines()  # unreadable file: let it raise
        drug_excluded_aliases = list(
            dict.fromkeys(line.strip() for line in raw_exclusions if line.strip())
        )
        if not drug_excluded_aliases:
            parser.error(
                f"--drug-exclude-file {exclude_file_path} contains no non-blank lines"
            )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    config = PipelineConfig(
        client=get_client(),
        output_dir=output_dir,
        db_path=Path(args.db),
        limit=args.limit,
        reclassify=args.reclassify,
        max_upstream_chars=args.max_upstream_chars,
        max_upstream_depth=args.max_upstream_depth,
        workers=args.workers,
        drug=drug,
        drug_aliases=drug_aliases,
        drug_excluded_aliases=drug_excluded_aliases,
    )

    run_pipeline(config, skip_extract=args.skip_extract, skip_canonicalize=args.skip_canonicalize, skip_prefilter=args.skip_prefilter)


if __name__ == "__main__":
    from utilities.provenance import recorded

    with recorded("treatment_sentiment"):  # main() names its database to the provenance YAML with writes()
        main()
