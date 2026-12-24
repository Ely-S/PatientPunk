#!/usr/bin/env python3
"""Join r/SCT's history files with its lines from the monthly archive files: one submissions and one comments file.

The output holds real usernames: keep it under the Git-ignored data/. Lines are copied unchanged; repeats are left
for Scrapers/transform_arctic_shift.py. Prints counts only. Needs the zstd command.

    python studies/sct/join_archive.py --history DIR --monthly DIR --out-dir data/sct --stem sct_2012-10_2026-10
"""
import argparse
import json
import subprocess
from pathlib import Path

SUBREDDIT = "SCT"


def sct_lines(archive: Path):
    """The archive's lines whose top-level subreddit is r/SCT (a crosspost only names it further down)."""
    needle = f'"{SUBREDDIT}"'.lower().encode()
    with subprocess.Popen(["zstd", "-dc", "--long=31", str(archive)], stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            if needle in line.lower() and (json.loads(line).get("subreddit") or "").lower() == SUBREDDIT.lower():
                yield line if line.endswith(b"\n") else line + b"\n"
    if proc.returncode:
        raise RuntimeError(f"zstd failed on {archive}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--history", type=Path, required=True, help="Directory with SCT_submissions.zst and SCT_comments.zst")
    parser.add_argument("--monthly", type=Path, required=True, help="Directory with YYYY-MM/{submissions,comments}.jsonl.zst")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--stem", required=True)
    args = parser.parse_args()
    months = sorted(p for p in args.monthly.iterdir() if p.is_dir())
    for kind in ("submissions", "comments"):
        out = args.out_dir / f"{args.stem}_{kind}.ndjson"
        with open(out, "xb") as f:  # x: never overwrite
            for archive in (args.history / f"{SUBREDDIT}_{kind}.zst", *(m / f"{kind}.jsonl.zst" for m in months)):
                n = 0
                for line in sct_lines(archive):
                    f.write(line)
                    n += 1
                print(f"{n:>7,}  {archive.parent.name}/{archive.name}", flush=True)
        print(f"-> {out.name}")


if __name__ == "__main__":
    main()
