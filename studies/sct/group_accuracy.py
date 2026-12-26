"""How well "says they have CDS" and "suspects CDS" do as one group, scored on the pilots' existing coding.

    uv run python studies/sct/group_accuracy.py --pilot data/sct/pilot_3=codebook_v3.toml --pilot data/sct/pilot_2=codebook_v2.toml --out group_accuracy.json

Worked out after the results were seen, because "says they have CDS" just failed by itself. No model is called and the
pass mark is the pilot's. The first pilot given is the one that decides. The output has shares and counts only.
"""
import argparse
import json
from pathlib import Path

import pilot
from authors import HAS, SUSPECTS, load_codebook
from sct_data import read_only

GROUP = "say they have or suspect CDS"


def score(folder: Path, codebook: Path) -> dict:
    """The pilot's own scoring, with both statuses renamed to the group's name."""
    groups, _ = load_codebook(codebook)
    drawn = json.loads((folder / "weights.json").read_text())
    with read_only(folder / "pilot.db") as conn:
        model = pilot.model_facts(conn, groups)
    coded, again = (pilot.coded_facts(folder / "codes.jsonl", kind, groups) for kind in ("coded", "recoded"))
    either = lambda facts: {p: {GROUP} if {HAS, SUSPECTS} & true else set() for p, true in facts.items()}  # noqa: E731
    field = pilot.score_fields({GROUP: "status"}, either(coded), either(model), drawn["weights"], drawn["random"], either(again))[GROUP]
    return {"pilot": folder.name, **field}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pilot", required=True, action="append", metavar="FOLDER=CODEBOOK")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    scores = [score(*map(Path, pair.split("=", 1))) for pair in args.pilot]
    args.out.write_text(json.dumps({"group": GROUP, "chosen_after_results": True, "pilots": scores}, indent=2) + "\n")
    for s in scores:
        print(s["pilot"], s["result"], s["precision"]["value"], s["recall"]["value"], s["self_agreement"])


if __name__ == "__main__":
    main()
