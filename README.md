# PatientPunk

Reddit, patient forums, and social media overflow with firsthand patient reports: symptoms, treatments tried, outcomes, comorbidities, demographics. This signal disappears into forum threads. PatientPunk is the infrastructure to aggregate it, normalize it, and make it queryable at scale.

Patient self-reports aren't soft evidence — they're the only source of ground truth for the lived experience of disease. No biomarker tells you whether someone can get out of bed. No clinical trial follows patients long enough to capture the years-long arc of ME/CFS or long COVID. Self-reported qualitative markers ("I crash after any exertion," "went from bedbound to functional on this protocol") are treated here as first-class fields — dimensions to slice and filter on, not noise to discard.

A researcher can ask:

> *"Do patients with ME/CFS, neuroinflammation, and brain fog report positive outcomes with LDN?"*

And get back:

> **64% positive · 20% negative · 16% no effect** *(312 reports)*

---

## Published analyses

Finished, self-contained data analyses built on this pipeline. Each folder reads on its
own (executed notebooks, figures, and methods); large source databases live on S3 and are
referenced, not committed.

| Analysis | Folder | Summary |
|---|---|---|
| **Pilot paper** — predictive validity of community sentiment | [`docs/RCT_historical_validation/`](docs/RCT_historical_validation/) | Pre-publication Reddit treatment sentiment vs. the outcomes of 6 published Long COVID RCTs; community sentiment correctly classified all 6 directional outcomes (Wilson-CI forest plot, full reproducibility package). |
| **FDA letter analysis** — LDN & Mestinon real-world evidence | [`studies/fda_letter/`](studies/fda_letter/) | RWE behind the FDA repurposing comment: use, dosing (~95% ≤ 4.5 mg), sentiment, and side-effect profiles for LDN (naltrexone) and Mestinon (pyridostigmine) across Reddit and the Phoenix Rising forum. |

---

## Architecture Overview

**[View pipeline diagram](docs/pipeline_diagram.pdf)**

The pipeline reads posts from a SQLite database and produces a sentiment database: for each post/comment × drug pair, did this author have a positive, negative, or mixed experience?

A key design principle: reply chain context is preserved. A short reply like "same, it really helped me" is correctly attributed to the drug being discussed in the parent post. Each entry carries both drugs_direct (mentioned in that post/comment) and drugs_context (inherited from upstream comments via the parent chain).

The pipeline also extracts demographics and conditions one post at a time (age, sex, country, state, city, and each condition with its severity, each with its quote). It resolves demographics into one current profile per user, and keeps each user's newest observation of each condition (Step 3a).

---

## Installation

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13.

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone and install dependencies
git clone https://github.com/Ely-S/PatientPunk.git
cd PatientPunk
uv sync

# Set up your LLM API key
cp .env.example .env
```

All pipeline commands are prefixed with `uv run`. Run tests with `uv run pytest -v`.

### LLM Provider

The pipeline supports two providers: **Anthropic** (direct) and **OpenRouter** (any model).
These can be set by the command line or (preferably) put them into the`.env` file in the project root — the pipeline loads it automatically.

**Option A — Anthropic (default):**
```bash
export ANTHROPIC_API_KEY=your_key_here
```

**Option B — OpenRouter:**
```bash
export OPENROUTER_API_KEY=your_key_here
```

Any model on [OpenRouter](https://openrouter.ai/models) works. Set `MODEL_FAST` and `MODEL_STRONG` in your `.env`:

```bash
OPENROUTER_API_KEY=your_key
MODEL_FAST=qwen/qwen-2.5-7b-instruct
MODEL_STRONG=qwen/qwen-2.5-7b-instruct
```

`MODEL_FAST` is used for extraction and prefiltering (high volume, cheap). `MODEL_STRONG` is used for sentiment classification (lower volume, needs accuracy).

| Model | Cost | Notes |
|-------|------|-------|
| `anthropic/claude-haiku-4.5` | $0.80/1M | Default fast model. Best JSON reliability. |
| `anthropic/claude-sonnet-4.6` | $3.00/1M | Default strong model. Best classification quality. |
| `qwen/qwen-2.5-7b-instruct` | $0.04/1M | 20x cheaper. Works end-to-end but more batch retries. |
| `qwen/qwen-2.5-72b-instruct` | $0.12/1M | Good balance of cost and quality. |

Start with `--limit 50` to test a new model cheaply before running on the full dataset.



The provider is auto-detected from whichever key is set. To force a specific provider:
```bash
export LLM_PROVIDER=openrouter   # or "anthropic"
```

### Using non-Anthropic models (Qwen, Llama, Gemini, etc.)

Any model available on [OpenRouter](https://openrouter.ai/models) can be used. Set the `MODEL_FAST` and `MODEL_STRONG` environment variables to the OpenRouter model ID:

```bash
# Step 1: Set your OpenRouter key
export OPENROUTER_API_KEY=your_key_here

# Step 2: Pick a model from https://openrouter.ai/models
#         Use the model ID exactly as shown on OpenRouter.
export MODEL_FAST="qwen/qwen-2.5-7b-instruct"
export MODEL_STRONG="qwen/qwen-2.5-7b-instruct"
```

---

## Running the Pipeline

### Step 1 — Get the Reddit Data

**Option A — Arctic Shift API**:

Pulls posts from r/covidlonghaulers via the [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift) API — no Reddit API key required. Usernames are SHA-256 hashed before touching disk.

```bash
uv run python Scrapers/scrape_corpus.py --months 6 --comments --user-histories
# Outputs:
#   output/subreddit_posts.json     posts (+ comments if --comments)
#   output/users/{hash}.json        per-author history (only with --user-histories)
#   output/corpus_metadata.json     run summary
```

Currently hardcoded to r/covidlonghaulers. See [Scrapers/README.md](Scrapers/README.md) for all flags, time estimates, and user history options. Note: the scraper writes to `output/`, not `data/`.

| Flag | Description |
|------|-------------|
| `--months N` | How many months back to scrape (default: 2) |
| `--weeks N` | Alternative: weeks instead of months |
| `--comments` | Fetch full comment trees (recommended) |
| `--user-histories` | Scrape each author's full Reddit history (adds 2-4 hours) |
| `--limit-posts N` | Stop after N posts (for testing) |

**Option B — Arctic Shift bulk download** (faster for large datasets):

Download NDJSON files from [Arctic Shift](https://arctic-shift.photon-reddit.com/), then transform:

```bash
uv run python Scrapers/transform_arctic_shift.py \
    --posts r_covidlonghaulers_posts_6_months.jsonl \
    --comments r_covidlonghaulers_comments_6_months.jsonl \
    --output output/subreddit_posts.json
```

Supports `.zst` compressed files. Works with any subreddit: pass `--subreddit NAME` (default: `covidlonghaulers`).

- **Repeats** are dropped by Reddit id only. A second post with the same author and title is kept, with its comments.
- **Bots** lose their author, so the import stores them under `deleted`: thread context, never a patient. The run lists the accounts it matched (`is_bot`); check it for people.
- **`--hash-key-file PATH`** hashes usernames with a secret key (HMAC-SHA-256). Without a key, anyone can hash a known username and find that person. Hashes made with a key do not match databases made without it or with another key. Keep the file outside the repository and the data, and back it up: without it, new data cannot be matched to old. To make one: `umask 077; set -o noclobber; openssl rand -hex 32 > ~/.config/patientpunk/NAME.key`.


### Step 2 — Import into SQLite database

```bash
mkdir -p data
sqlite3 data/posts.db < schema.sql
uv run python src/import_posts.py \
    --reddit-posts output/subreddit_posts.json \
    --output-db data/posts.db
```

Posts and comments with no author (deleted or removed accounts) are stored under the user `deleted`; readers that count or profile patients skip it. The import prints how many rows it skipped.

### Step 3a — Demographic extraction *(who are the patients?)*

Sends each post or comment, title included, to a fast model on its own, and stores what its author explicitly says about themselves as claims in `demographic_claims`: `age`, `sex`, `country`, `state` and `city` (where they live, not where they travelled for care), each with the quote it came from. The same call returns the illnesses and symptoms the author says they have or had, stored as observations in `conditions` with the post, a severity (`mild`, `moderate`, `severe`, `resolved`, or empty when the post doesn't say) and the quote (#220). `resolved` is kept only when its quote is the post's own words and says the condition is gone ("went away", "recovered", "no longer have"); past-tense storytelling such as "when I started getting PEM", a denial ("hasn't gone away", "not in remission") and a relapse ("came back") get an empty severity. Posts by deleted authors are never sent. A removed or deleted body is left out, so such a post is sent as its title alone, or, with no title, recorded as read without a model call. A post the provider's content filter blocks is recorded as read, since it would be blocked every time, and keeps the claims and conditions an earlier read found: a block says nothing about what the post states. Code then resolves each user's claims into one `user_profiles` row (below).

Conditions change, so every observation is kept. Common aliases share one name ("LC" and "long-covid" are `long covid`, "CFS" is `me/cfs`); others are kept in lower case as the model wrote them, and the author's words are in `evidence`. The view `condition_observations` holds each post's conditions from its newest demographics read, so a `--reread` that no longer finds a condition retracts it. A reply without a conditions list says nothing about the post, so it keeps what an earlier read found; only an explicit empty list retracts. `conditions_latest` has one row per user and condition: its type, the newest severity a post stated (so `resolved` marks a condition that has gone, and a later mention of it shows it is back, with an empty severity; a negated severity such as "not severe" is empty), `first_seen` and `last_seen` post dates, and `n_posts`. The condition filter in `query_treatment_outcomes` matches `condition_observations`, under the same names and by whole words of the term as typed or of its canonical name, so `condition="LC"` finds `long covid` (but not "alcohol"), and "cramp" finds "leg cramp". Rows from CSV loads never count, since their run never read the post, and nor do rows from older runs that read conditions per user, which have no post. A database whose posts were read before this change gets no conditions from those posts until a `--reread`; each run warns how many there are.

A run reads only the posts no demographics run has read since the newest finished `--reread` run, so later runs read new posts only, and a post whose read failed is read again next time. Use `--reread` after a prompt change. A `--reread` that stops before finishing (a bad key, Ctrl-C) isn't resumed by an ordinary run, which warns and reads only new and failed posts. Run `--reread` again to start over; replies already cached for the same prompt cost nothing. `--dry-run` prints how many posts (one model call each), users and approximate input tokens a run would send, without calling the model. A reply that is still unreadable after retries at temperature 0.7 and 1.0, or a request that keeps failing in transit, fails that post: the post stays unread, and its author keeps their previous profile until all of their posts are read. `--reread` can't be combined with `--limit`, because a partial reread would make the next run reread everything it skipped. A permanent API error stops the run.

Age claims keep what the author wrote: a number, or a range or decade. Sex claims keep the author's words, every value of a multi-value answer included ("non-binary | female"). The profile's `sex` is normalized from them by a rule: non-binary wins over a binary value, everyday words count as the sex they name ("guy", "mom"), other words are ignored ("female | suspected intersex" is `female`), and anything else ("trans man", "MTF", "female | male") leaves `sex` empty. The words themselves are in `sex_stated` (#214). The profile's `location` is `country / state` with one spelling per country and US state ("US", "USA" and "the States" are `United States`, "TX" is `Texas`); other places are kept as written. `city` and `sex_stated` are free text that, with age and conditions, can identify a person: keep them, and `unified`'s `demo_city` and `demo_sex_stated`, out of anything shared or published.

```bash
uv run python src/extract_demographics_conditions.py --db data/posts.db
```

| Flag | Description |
|------|-------------|
| `--db` | Path to SQLite database (required) |
| `--limit N` | Read the posts of at most N users (default: all) |
| `--reread` | Read every post again, for example after a prompt change |

`user_profiles` keeps every run's row for a user. The view `user_profiles_latest` holds each user's row from their newest run of this script, and every demographics reader uses it: the filters in `query_treatment_outcomes`, `load_db.py`'s `unified` table and `cluster-prep --db`. Only Step 3a writes `user_profiles`: this script, and the resolve step in `src/resolve_demographics.py` described below. Rows that older versions of `load_db.py` loaded from CSVs never count as current. To use demographic filters on a database built before this view existed, apply the schema to a writable copy first, never to a published snapshot itself:

```bash
cp reddit_snapshot.db work.db
uv run python -c "from pathlib import Path; from patientpunk.db import init_db; init_db(Path('work.db')).close()"
```

`post_runs` records every post a demographics run read, and the view `demographic_claims_latest` keeps each post's claims from its newest reading run, so a re-read replaces or retracts older claims. At the end of each run, `resolve_profiles` in `src/resolve_demographics.py` turns every read user's claims into a `user_profiles` row under the run, writing a row only when a user's profile changes, so a run that stopped before this step is finished by the next one. Each row keeps `age` in years, moved forward to the user's own newest post, so it stops changing once they stop posting, beside its `age_bucket`; when the author gave a range or decade instead of a number, `age` is its midpoint, a real number ("30s" and "mid-30s" are 35, "early 40s" 42.5, "late 30s" 37.5, "25-34" 29.5; decades in words, such as "mid thirties", count too). A newer range or decade doesn't replace an exact age in the same decade ("34", then "30s", stays 34). An age the post gives in the past tense ("I was 35 when I got sick"), or as a bare number without its quote, isn't kept. Sex is the newest statement, country the newest country, and state the newest state from that country; city is the newest city, cleared when a later post names a different country or state. `ever_minor` is 1 when any of the user's age claims was under 18 when written (a range by its youngest age, so "16-20" counts), 0 when none was, and empty without an age claim; use it to exclude minors' posts. A US state named without a country counts as the United States. Disagreeing claims are counted in the end-of-run summary. `cluster-prep` uses the decade, and `unified` carries both as `demo_age_bucket` and `demo_age`. The `deleted` placeholder never gets a profile.


### Step 3b — Drug sentiment *(what do they say about treatments?)*

A general-purpose pipeline for building a sentiment database across all drugs and interventions mentioned in the corpus. It automatically discovers every drug/supplement/intervention mentioned — including categories like "antihistamines", enzymes like "DAO", and generic references like "an oral antibiotic" — normalizes synonyms, and classifies how each author feels about each treatment, without any hardcoded drug list.

A key design principle: **reply chain context is preserved**. Each entry carries both `drugs_direct` (mentioned in that post/comment) and `drugs_context` (inherited from upstream comments). A short reply like "same, it really helped me" is correctly attributed to the drug being discussed in the parent post.

```bash
uv run python src/run_sentiment_pipeline.py \
    --db data/posts.db \
    --output-dir outputs
```

Add `--limit 50` for a quick demo run.

| Flag | Description |
|------|-------------|
| `--db` | Path to SQLite database (required) |
| `--output-dir` | Directory for intermediate files (required) |
| `--limit N` | Process only the first N posts/comments (default: all) |
| `--skip-extract` | Skip extraction step (use existing tagged_mentions.json) |
| `--skip-canonicalize` | Skip synonym normalization |
| `--skip-prefilter` | Skip prefilter, send all pairs directly to classifier |
| `--reclassify` | Re-classify all pairs, even those already in the database |
| `--max-upstream-chars N` | Truncate upstream comment text to N chars (default: unlimited) |
| `--max-upstream-depth N` | Max upstream hops for drug context (default: unlimited) |
| `--workers N` | Parallel workers for LLM calls during extract/classify (default: 3, use 1 for sequential) |
| `--drug NAME` | Restrict extract + canonicalize + classify to one target drug and its synonyms. |

#### Single-drug mode (`--drug`)

When iterating on prompts or investigating one drug's results, restricting the pipeline to a single target skips almost all LLM cost. On the first run, the pipeline asks the strong model once for the target's common names, abbreviations, brand/generic names, and plausible misspellings (≤30), and caches the list to `outputs/aliases_<target>.json` (hand-editable JSON array). From that point:

- **Extract** skips the LLM entirely. Every post/comment is regex-matched (word-boundary, case-insensitive) against the alias list — matches get `drugs_direct = [target]`, non-matches get `[]`. Upstream context (`drugs_context`) still propagates via the usual parent-chain walk, so a short reply under a matching parent is correctly tagged.
- **Canonicalize** skips the batch synonym pass. It reuses the same alias cache to merge aliases → target, filters `canonicalized_mentions.json` to target-mentioning entries, and upserts only the target row to `treatment`.
- **Classify** filters its work queue to `drug == target`.

Net effect: one alias-lookup LLM call the first time, **zero** LLM calls for extract or canonicalize on subsequent runs — only the classify step spends tokens.

```bash
# First pass: extract + targeted canonicalize + classify on LDN only
# (first-time LDN run fetches aliases once and caches to outputs/aliases_ldn.json)
uv run python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs --drug ldn

# Iterate on the classifier without re-running extract:
# (reuses cached aliases_ldn.json — no extra LLM call)
uv run python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs \
    --drug ldn --skip-extract --reclassify
```

To add or remove synonyms for a target, edit `outputs/aliases_<target>.json` directly and rerun — the cache is a plain JSON array of lowercase strings.

`--drug-file path` replaces the LLM alias lookup with a hand-curated list (one spelling per line, first line canonical). `--drug-exclude-file path` lists spellings of a *different* compound that contains the target's name; a match that sits inside one of those spellings does not count, while a post that names both separately still does. The lists live in `drug_files/` (one spelling per line; `drug_files/README.md` has the format). The exclude input for a compound is simply the other compound's own list:

```bash
uv run python src/run_sentiment_pipeline.py --db data/posts.db --output-dir outputs \
    --drug-file drug_files/78dhf.txt --drug-exclude-file drug_files/4dma-78dhf.txt
```

Steps 3a and 3b are independent — run in either order. Both are keyed on `author_hash` (SHA-256 of username, or HMAC-SHA-256 if the corpus was converted with a key).

### Step 3c — Variable extraction *(structured clinical fields)*

A separate, more thorough LLM-based extraction pipeline that pulls 20+
structured fields per patient (conditions, medications, functional status,
demographics, etc.) — see [variable_extraction/README.md](variable_extraction/README.md)
for the full CLI. Minimal run:

```bash
cd variable_extraction
uv run python main.py run --schema schemas/covidlonghaulers_schema.json
```

Writes `output/records.csv`, independent of `data/posts.db`. Demographics come
only from Step 3a (`user_profiles_latest`). This pipeline no longer extracts `age`, `sex_gender` or
`location_country` (#195); in an older `records.csv` those columns are ignored, and `--resume` drops
them from an older checkpoint.

### Step 4 — Build the unified analysis database

Merges `data/posts.db` (corpus + drug sentiment, and any Step 3a profiles) with
`records.csv` from Step 3c into a single SQLite database, keyed on `author_hash`:

```bash
uv run python load_db.py
# or explicitly:
uv run python load_db.py --posts-db data/posts.db --records output/records.csv \
    --db patientpunk.db
```

| Flag | Description |
|------|-------------|
| `--posts-db` | SQLite DB with corpus + drug sentiment (default: `data/posts.db`) |
| `--records` | variable-extraction `records.csv` (default: `output/records.csv`) |
| `--db` | output unified database (default: `patientpunk.db`) |
| `--schema-sql` | schema DDL to apply (default: `schema.sql`) |

`patientpunk.db` (a full copy of `posts.db` plus new tables) holds:

- `user_profiles` — copied from `posts.db` as written by Step 3a; `load_db.py` adds none
- `conditions` — conditions from `records.csv`
- `variables` — the canonical EAV table: one row per `author_hash × field × run`,
  including inductively-discovered fields; the source of truth for extracted data
- `unified` — a derived, wide clustering-ready table (one row per record, one
  column per field, `demo_*` columns from `user_profiles_latest`, plus per-author
  drug-sentiment rollups); regenerated from
  `variables` + related tables on every `load_db.py` run, not itself a source of truth

Requires `data/posts.db` (Step 2) and `output/records.csv` (Step 3c) to already exist.

---

## Drug Sentiment Pipeline — Internals

### Step 1 — Extract (`pipeline/extract.py`)

Reads posts/comments from the `posts` table in SQLite. Asks a fast model (e.g. Haiku) to identify all drugs/supplements/interventions mentioned. Extracts specific drugs, brand names, abbreviations, drug categories ("antihistamines", "beta blocker"), enzymes/supplements ("DAO", "probiotics"), and generic references ("an oral antibiotic"). Uses batching (10 texts per call) with automatic retry on any output count mismatch — splits into smaller sub-batches and retries, up to 2 levels of recursion. Any mismatch is treated as a failure; results are never silently truncated or padded. Saves to `tagged_mentions.json` every 1000 items.

**Upstream context:** For each comment, `drugs_context` is computed by walking up the parent chain (up to the maximum number of steps specified) and collecting all `drugs_direct` from upstream comments. This ensures a reply to an LDN thread carries LDN in its context even if it doesn't mention LDN by name.

**Question-only filter:** Entries that are pure questions (e.g. "Has anyone tried LDN?", "What dose did you start on?") are dropped at extract time via `is_only_questions()`. They still contribute `drugs_direct` to children's upstream context, but don't themselves reach classify.

**Targeted mode (`--drug`)**: the LLM extract step is replaced by a regex alias match against the cached `outputs/aliases_<target>.json` list. Every post/comment is matched case-insensitively at word boundaries; matches get `drugs_direct = [target]`, non-matches get `[]`. No tokens spent on extract. Upstream context propagation is unchanged.

**Output:** `tagged_mentions.json` — intermediate file with drug mentions per entry.

### Step 2 — Canonicalize (`pipeline/canonicalize.py`)

Collects all unique drug names from `tagged_mentions.json`, sends them to the strong model in a large single-pass batch (up to 3500 names), and merges true synonyms (e.g. `"low dose naltrexone"` → `"ldn"`, `"pepcid"` → `"famotidine"`). Writes a separate `canonicalized_mentions.json` — the original `tagged_mentions.json` is left untouched so you can rerun canonicalize without redoing extract.

**Rule:** only collapses true synonyms — does NOT merge a specific drug into a broader category (e.g. `famotidine` and `antihistamines` stay separate). The prompt returns merges-only output (omitting identity mappings), so token usage scales with merge rate rather than name count.

Also populates the `treatment` table from the drug names and canonical map. Each unique drug name becomes a row; aliases are stored as a JSON array. Uses `INSERT OR IGNORE` so re-runs are safe.

With `--drug NAME`, canonicalize skips the batch synonym pass. Instead it calls `get_drug_aliases(NAME)` once (strong model asked for common names, abbreviations, brand/generic names, and plausible misspellings — up to 30), caches the result to `outputs/aliases_<NAME>.json`, and reuses the cache on later runs. All aliases merge into the target, `canonicalized_mentions.json` is filtered to entries mentioning the target, and only the target row is upserted to `treatment`. The cache file is plain JSON and can be hand-edited to add/remove synonyms.

Can be skipped with `--skip-canonicalize` (raw drug names inserted into the treatment table with no aliases).

### Step 3 — Classify (`pipeline/classify.py`)

For each entry × drug pair, classifies the author's sentiment. Two-stage process to minimize API cost:

Classify reads from `canonicalized_mentions.json` if it exists, otherwise falls back to `tagged_mentions.json`.

1. **Fast Model prefilter** (cheap) — asks "does this author express personal experience with this drug?" Batches 20 items per call. Explicitly rejects research discussions, off-topic replies, and author-doesn't-use-it cases. (Pure question posts are already dropped at extract time.) Results cached to `prefilter_results.json` — skipped on re-run.

2. **Strong Model classifier** (accurate) — for entries that pass, classifies sentiment and signal strength. Batches 5 items per drug (shared system prompt). The system prompt includes synonym info from the `treatment` table so the model knows "naltrexone" in upstream comment text = "ldn". The subreddit name is read from the database and injected into the prompt.

**Reply chain handling:** Upstream comment text is included in both the prefilter and classifier so the model can resolve pronouns ("I love it too" → positive, where "it" = the drug in the parent post).

**Output:** Rows in `treatment_reports` table, written incrementally via `ReportWriter`. Each row links a `post_id` to a `drug_id` with sentiment, signal strength, and any reported side effects. Each side effect stores its name and an optional explicitly stated severity. Progress is preserved across crashes; on re-run, pairs already in the table are skipped.

| Column | Values |
|--------|--------|
| `sentiment` | `positive`, `negative`, `mixed`, `neutral` |
| `signal_strength` | `strong`, `moderate`, `weak`, `n/a` |
| `side_effects` | JSON objects with `effect` and nullable `severity` |

---

## Run traceability

Each pipeline run creates a new row in `extraction_runs` with a unique `run_id`, along with the timestamp, git commit hash, extraction type, and config used. Every row written to `treatment_reports`, `user_profiles`, `conditions`, and `variables` is tagged with this `run_id`, so results are always traceable to the exact run that produced them.

Re-running the pipeline does not delete old data. The classify step skips `(post_id, drug_id)` pairs that already exist in `treatment_reports`, so only new pairs are processed. Use `--reclassify` to force re-classification of all pairs — old results are preserved with their original `run_id` alongside the new ones.

---

## Crash recovery

The pipeline is designed to resume after interruptions:

- **Extract:** Already-extracted entries are cached in `tagged_mentions.json` and skipped on re-run. Saves every 1000 items.
- **Canonicalize:** Re-runs fully (single strong-model call on the unique drug name list; with `--drug` it's one LLM call the first time and zero on subsequent runs via the cached `aliases_<target>.json`). Treatment table uses `INSERT OR IGNORE`. Writes `canonicalized_mentions.json` separately, so rerunning canonicalize never invalidates `tagged_mentions.json`.
- **Classify:** `ReportWriter` loads all existing `(post_id, drug_id)` pairs at startup and skips them. Commits to SQLite every 5 writes, so at most 5 results are lost on crash.

---

## Output

Results live in the `treatment_reports` table:

```sql
-- All reports for a specific drug
SELECT tr.*, t.canonical_name
FROM treatment_reports tr
JOIN treatment t ON tr.drug_id = t.id
WHERE t.canonical_name = 'ldn';

-- Sentiment breakdown per drug
SELECT t.canonical_name, tr.sentiment, COUNT(*) as n
FROM treatment_reports tr
JOIN treatment t ON tr.drug_id = t.id
GROUP BY t.canonical_name, tr.sentiment
ORDER BY t.canonical_name, n DESC;

-- Top drugs by report count
SELECT t.canonical_name, COUNT(*) as n
FROM treatment_reports tr
JOIN treatment t ON tr.drug_id = t.id
GROUP BY t.canonical_name
ORDER BY n DESC
LIMIT 20;
```

---

## Built at

Biotech Hackathon · San Francisco · April 4, 2026 · Frontier Tower

```
██████╗ ██╗ ██████╗     ██████╗ ██╗   ██╗███╗   ██╗██╗  ██╗
██╔══██╗██║██╔═══██╗    ██╔══██╗██║   ██║████╗  ██║██║ ██╔╝
██████╔╝██║██║   ██║    ██████╔╝██║   ██║██╔██╗ ██║█████╔╝
██╔══██╗██║██║   ██║    ██╔═══╝ ██║   ██║██║╚██╗██║██╔═██╗
██████╔╝██║╚██████╔╝    ██║     ╚██████╔╝██║ ╚████║██║  ██╗
╚═════╝ ╚═╝ ╚═════╝     ╚═╝      ╚═════╝ ╚═╝  ╚═══╝╚═╝  ╚═╝
```
