# r/SCT community knowledge

What members of r/SCT say cognitive disengagement syndrome (CDS, formerly sluggish cognitive tempo) feels like, how it
affects daily life, and what they report about atomoxetine, lisdexamfetamine and methylphenidate. The result is a static
website of aggregated counts. These are counts of what people chose to write, not of how common anything is or how well
a drug works.

**The theme reading and the validation coding are done by a model, not a person.** `gpt-6.2-sol` read the posts for
themes, `gpt-6.1-terra` codes the pilot, and `gpt-6-luna` does the extraction that is scored against that coding, except what each
drug did, which `gpt-6.1-terra` reads too. Because Terra would otherwise only be checked against itself there, `gpt-6.2-sol`
codes 50 posts about the drugs, in one call and without seeing any other answer. So precision and recall here
mean agreement with another model from the same company, which may share its mistakes, and "self-agreement" is a model
repeating itself. Neither is agreement with a person. Anything published has to say so. A person can still read or check a
subset ([below](#reading-or-checking-by-hand)).

## What stays out of Git

Everything under `data/` is ignored. Never commit, paste or log:

- databases, the reading and pilot folders, reply caches: they hold post text
- post ids and user hashes: they lead back to authors
- the username hash key, `.env` files
- the codebook, plan and draft symptom list: Eli keeps these out of Git

Post text goes only to Codex, on a ChatGPT sign-in. Look at counts and logs, not posts, when checking a step.

## Before you start

Run everything from the root of this checkout, with `codex login` done. In a worktree, `data/` is in the main checkout, so
use full paths:

```bash
D=/path/to/PatientPunk/data/sct
CORPUS=$D/sct_2012-10_2026-10.db
BOOK=/path/to/codebook.toml
```

A usage limit stops a run on purpose. Finished replies are cached, so rerun the same command after the reset. If Codex
offers to use paid credits, stop and ask Eli.

## The steps, in order

**1. Draw and read.** The codebook starts with the published symptoms and statuses; the reading adds the themes. 100 items, then batches of 25 until two in a row add no theme or the
drawn items run out. `merge` groups the many fine notes into 12 to 20 themes.

```bash
uv run python studies/sct/draw_reading.py --db $CORPUS --out $D/reading
uv run python studies/sct/ask_model.py read  --dir $D/reading --codebook $BOOK
uv run python studies/sct/ask_model.py merge --dir $D/reading --codebook $BOOK
uv run python studies/sct/codebook_tools.py notes --reading $D/reading
```

`notes` writes `themes.md` and `codebook_themes.toml` there. It uses `log.jsonl` (a person's reading) if there is one, else
`log_sol.jsonl` (the model's); `--log` picks one.

**2. Finish the codebook.** Fill in any TODO, check every meaning and example, and join the themes to the status and symptom labels.

```bash
uv run python studies/sct/codebook_tools.py check --codebook $BOOK --db $CORPUS
```

It lists what is missing, and any label whose example shares five words in a row with a real post. **Eli approves the codebook.**

**3. Pilot.** The pilot leaves out every author drawn in step 1.

```bash
uv run python studies/sct/pilot.py corpus --db $CORPUS --reading $D/reading --out $D/pilot
uv run python studies/sct/run_extraction.py --db $D/pilot/pilot.db --codebook $BOOK --work $D/pilot/work
uv run python studies/sct/pilot.py draw --dir $D/pilot --codebook $BOOK
uv run python studies/sct/ask_model.py code --dir $D/pilot --codebook $BOOK --what posts
uv run python studies/sct/ask_model.py code --dir $D/pilot --codebook $BOOK --what again
uv run python studies/sct/ask_model.py code --dir $D/pilot --codebook $BOOK --what authors
```

Then the check on drug results: 50 posts with a drug report, drawn with known chances, coded by `gpt-6.2-sol` in one call.
It is made once. If that reply is unusable the command says so and asks nothing more.

```bash
uv run python studies/sct/pilot.py check-sample --dir $D/pilot --codebook $BOOK
uv run python studies/sct/ask_model.py check --dir $D/pilot --codebook $BOOK
```

`pilot.py score` then compares the extraction and Terra's coding with it. Fifty posts can show a large problem, not rule out a
small one, and a drug report that the extraction missed can't be among them.

Then score. No post is read more than twice by the same step, so there is no second run of the extraction. `work/labels.log`
says how many labels both passes found and how many only one did, which shows how steady the labeling is.

```bash
uv run python studies/sct/pilot.py score --dir $D/pilot --codebook $BOOK
```

A field passes with self-agreement of at least 0.67 and precision and recall of at least 0.80. With fewer than 30 true
examples it is "not validated", whatever its score. `score` refuses a sample that isn't fully coded, or a second round of under 100 posts. Fix a failing field and test it on new posts, or drop it.
New posts come from people the first pilot never touched. Repeat the commands above in a new folder, starting with:

```bash
uv run python studies/sct/pilot.py corpus --db $CORPUS --reading $D/reading --out $D/pilot_2 --after $D/pilot
```

**4. Freeze.** Commit first: it refuses a checkout with changes.

```bash
uv run python studies/sct/freeze.py write --codebook $BOOK --db $CORPUS --out $D/freeze.json
```

It records the extraction and coding models and their effort, the prompts, scripts, drug lists and codebook, and prints one hash.
**Eli time-stamps that hash**; the script sends nothing anywhere. Check just before the full run, and again after:

```bash
uv run python studies/sct/freeze.py verify --codebook $BOOK --manifest $D/freeze.json
```

**5. Full extraction.** The steps write to the database, so work on a copy, and follow
[database-provenance.md](../../docs/database-provenance.md).

```bash
sqlite3 $CORPUS ".backup '$D/sct_2012-10_2026-10_extracted.db'"
uv run python studies/sct/run_extraction.py --db $D/sct_2012-10_2026-10_extracted.db --codebook $BOOK --work $D/full
```

The run is not repeated at the end, so it can't show whether the model behind the name changed partway. The website says so.

**6. Analyse and recalculate.** Both outputs hold counts only.

```bash
uv run python studies/sct/analysis.py --db $D/sct_2012-10_2026-10_extracted.db --codebook $BOOK --out $D/results.json
uv run python studies/sct/recalculate.py --db $D/sct_2012-10_2026-10_extracted.db --codebook $BOOK --out $D/recalculated.json
```

`--accuracy` would add a share improved that allows for labeling mistakes. It is left out: it only covers posts where both models saw an
effect, and the third pilot showed that reports of no improvement are missed more often than improvements, so it would look more exact than it is.

`recalculate.py` works the published figures out again with separate code.

**7. Website.** It is built from the aggregates; no model runs when someone visits.

```bash
uv run python studies/sct/group_accuracy.py --pilot $D/pilot_3=$BOOK --pilot $D/pilot_2=/path/to/codebook_v2.toml --out $D/site/group_accuracy.json
uv run python studies/sct/build_site.py --results $D/site/results.json --codebook $BOOK --content $D/site/content.toml \
    --report $D/site/report.json --group $D/site/group_accuracy.json --out $D/site/draft --draft
```

`group_accuracy.py` scores "say they have or suspect CDS" as one group on the pilots' existing coding. `site/conditions.toml` lists which
spellings count as the same condition; `analysis.py` and `recalculate.py` both read it and count separately. These were added after the
full run and after seeing results, so `freeze.py verify` now reports changes. The site's Methods page lists every choice made after the results.
With `medicines_exploratory = true` in the content file, the medicines page also shows three things as exploratory: members' overall
verdicts, what changed for CDS symptoms, and what members say each medicine helped with. Those labels did not pass, or were never checked, and the
page says so. A group of under 10 is never shown, and `recalculate.py` counts these figures again too.
`$D/site/report.json` is `pilot_3` scored again after a fix: scores are now rounded down, so 0.7996 no longer passes a mark of 0.80. The original
`$D/pilot_3/report.json` is kept.

Examples in members' words are never shown, only paraphrases, and only after a person has checked each one:

```bash
uv run python studies/sct/paraphrase.py make   --dir $D/site/paraphrases --db $D/sct_2012-10_2026-10_extracted.db --codebook $BOOK
uv run python studies/sct/paraphrase.py review --dir $D/site/paraphrases
uv run python studies/sct/paraphrase.py apply  --dir $D/site/paraphrases --content $D/site/content.toml
```

`make` draws up to three posts for each theme, one per author, and `gpt-6-luna` writes one anonymous sentence about each. It leaves out posts
about the three medicines and posts that mention self-harm, and rejects a sentence that shares five words in a row with its post. This reads
those few posts a third time, which Eli allowed for this sample only. `review` opens a page on this computer; `apply` adds only what was approved.

**Eli approves the website and anything published**, and runs the member review.

## Reading or checking by hand

Both pages run on this computer only, save as you go, and never show what a model said. They are optional.

```bash
uv run python studies/sct/reading_page.py --dir $D/reading
```

This writes `log.jsonl` beside the model's log and does not mix with it.

To check the models' coding, code 150 of the pilot's posts without seeing any model's answer:

```bash
uv run python studies/sct/pilot.py hand-draw  --from $D/pilot_3 --dir $D/pilot_by_hand --codebook $BOOK
uv run python studies/sct/coding_page.py --dir $D/pilot_by_hand --codebook $BOOK
uv run python studies/sct/pilot.py hand-score --from $D/pilot_3 --dir $D/pilot_by_hand --codebook $BOOK
```

`hand-score` compares both the extraction and Terra's coding with the person's, at any point. The posts come in random order, so stopping early
still gives a valid, less precise result. Nothing counts as passing until the person has coded some posts a second time, at least 14 days later.

## Files

| File | What it does |
|---|---|
| `sct_data.py`, `authors.py` | Who counts, and one answer per author |
| `draw_reading.py`, `ask_model.py`, `codebook_tools.py` | Draw, read for themes, turn the notes into a codebook |
| `run_extraction.py` | Every extraction step on one database |
| `pilot.py`, `freeze.py` | Sample and score; record what the study runs with |
| `analysis.py`, `recalculate.py`, `build_site.py` | Results, their independent check, the website |
| `group_accuracy.py`, `paraphrase.py` | Accuracy of the joint CDS group; paraphrased examples and their review page |
| `reading_page.py`, `coding_page.py`, `local_page.py` | The optional pages for reading and coding by hand |

Tests use invented posts only: `uv run pytest -q tests/test_sct_*.py`.
