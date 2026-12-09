# Trial-recruitment search

Status: accepted, 2026-12-05; reworked 2026-12-06 to build with the main pipeline only

A trial team wants to know how many people in a patient community meet a set of eligibility
criteria (age, sex, place, conditions, treatments tried, words in their posts), and who they are,
so they can be contacted. This study searches a database the main pipeline built; it builds
nothing of its own.

## Re-running the analysis

### Building a community's database

Download the subreddit's posts and comments as two `.jsonl` files from the Arctic Shift download
tool (https://arctic-shift.photon-reddit.com/download-tool). From the repository root, with
`<data>` standing for `PatientPunk_data` beside the checkout (or `PATIENTPUNK_DATA`):

```
uv run python Scrapers/transform_arctic_shift.py --posts <posts.jsonl> --comments <comments.jsonl> --subreddit pancreaticcancer --keep-usernames --output <data>/trial_recruitment/pancreaticcancer/corpus.json
uv run python -c "import sys; from patientpunk.db import init_db; init_db(sys.argv[1]).close()" <data>/trial_recruitment/pancreaticcancer/recruitment.db
uv run python src/import_posts.py --reddit-posts <data>/trial_recruitment/pancreaticcancer/corpus.json --output-db <data>/trial_recruitment/pancreaticcancer/recruitment.db --subreddit pancreaticcancer
uv run python src/extract_demographics_conditions.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db
uv run python src/extract_demographics_conditions.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --patient-role
uv run python src/run_sentiment_pipeline.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --output-dir <data>/trial_recruitment/pancreaticcancer/treatments
```

- `--keep-usernames` keeps who to contact.
- `--patient-role` reads who the patient is.
- The treatment pipeline stores the treatments each post names.
- Record the commands above in `recruitment_provenance.yaml` beside the database, then finalize
  the database (checkpoint, integrity check, hash) as `docs/database-provenance.md` describes.
- Each model step can run with `--dry-run` first, to see what it would send.
- Each one skips what an earlier run read, so a stopped run is run again, not started over.

Twelve months of r/pancreaticcancer (40,329 posts and comments) cost $16.18 with
`deepseek/deepseek-v4.1-flash` on OpenRouter. About three quarters of that was the treatment
pipeline's personal-use prefilter.

### Searching it

From the repository root:

```
uv run python studies/trial_recruitment/run_recruitment.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --age-min 50 --condition "pancreatic cancer"
```

It prints the funnel and the first 20 people as markdown (`--out` writes it to a file), and `--json` writes
every match with each value's quote and link. `--help` lists every criterion. Conditions match as the
pipeline's condition filter does (#239): whole words of the name or of its canonical name, so "PDAC"
finds pancreatic cancer. Treatments match their canonical name.

### The page

The same search as a local web page, from `studies/trial_recruitment` so Streamlit picks up
`.streamlit/config.toml`, which serves it to this computer only:

```
uv run python -c "import sqlite3, sys; sqlite3.connect(sys.argv[1]).close()" <data>/trial_recruitment/contacts.db
uv run --group ui streamlit run app.py -- --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --contacts <data>/trial_recruitment/contacts.db
```

Give `<data>` as an absolute path here, since these run from `studies/trial_recruitment`. The first
command creates the contact record once; the page refuses a `--contacts` file that doesn't exist or
isn't a contact record, so a mistyped path can't start an empty record and let someone who opted out
be messaged.

Selecting a person opens their values with quotes and links, and a **Message** button. It opens
Reddit's own message page addressed to them with the invitation filled in, which you read and send
yourself; nothing is sent from the page. The subject and message are shown above the button, filled in
from `invitation.txt` with the person's username, and can be edited there first. The button stays off
while the text still says PLACEHOLDER. Use the trial's approved
wording, never mention what the person posted, keep the number of messages modest, and stop on any
complaint: Reddit can treat repeated unsolicited messages as spam. A moderator-approved post or Reddit
ads aimed at the community are the lower-risk routes.

After sending, press **I sent it**; when someone replies that they'd rather not hear from us, press
**They opted out**. Both add a row to the `--contacts` database (use one for every community, since a
person can post in several), and the Message button stays off for anyone in it. The table's Contacted
column shows who has been. Rows are only added; a mistaken one is removed with
`sqlite3 contacts.db "DELETE FROM contacts WHERE rowid = (SELECT MAX(rowid) FROM contacts WHERE username = 'name')"`.
The database names people, so it stays with the recruitment databases.

## Files

- `search.py`: `load_people` (one person per author) and `search` (the criteria, the funnel, the matches).
- `run_recruitment.py`: the command line.
- `app.py` and `.streamlit/config.toml`: the page.
- `invitation.txt` and `invitation.py`: the invitation and the link to Reddit's message page.
- `contacts.py`: the record of who was messaged or opted out.
- `tests/test_trial_recruitment.py`, at the repository root: the search on a small database in the main schema.

## Decisions

1. **The main pipeline builds the database.** The usernames, links, treatment mentions and
   patient roles a search needs are stored by the pipeline's own steps (`--keep-usernames`,
   `--patient-role` and the treatment pipeline's `treatment_mentions`), so there is
   one pipeline and its validation applies.

2. **Who the patient is comes from a second prompt, not a change to the demographics prompt.**
   `--patient-role` asks whether the author is the patient or a carer and, for a carer, the
   patient's relation, age, sex, conditions and whether the post says they have died. The
   demographics prompt was tuned against hand labels (`docs/demographics_labeling.md`); editing it
   would mean labelling again. The cost is one more LLM call per post.

3. **People are resolved when the search runs, not stored.** `load_people` builds one person per
   author in memory from the claim tables. There is no derived table to fall out of date, and at
   this size (tens of thousands of posts) it takes a second or two.

4. **A person describes the patient; place is always the author's.** For a carer, age, sex and
   conditions are the patient's, taken only from posts about the relation the author writes about
   most, so one relative's age is never paired with another's illness. The author's own age, sex
   and conditions are dropped for a carer.

5. **Treatments carry how they are known.** `reported` means the author described their own use
   (a `treatment_reports` row). `mentioned` means any post of theirs names the drug, advice to
   someone else included. A carer's treatments are always `mentioned`, because the treatment
   pipeline records only the author's own use, and leave out posts about another relative or
   written as a patient. The search counts both as treatments tried; `--reported-only`, or a
   switch on the page, keeps only reported use.

6. **Authors are named; evidence is linked.** Each person carries their Reddit username (the
   `usernames` table). Each value keeps the quote it was read from and the link to that post or
   comment (`posts.metadata`), so a reviewer can check it at the source. The role step asks the
   model again when a quote is not in its post; the demographics step does not make that check,
   so its quotes can be reworded. A treatment has the link only: the treatment pipeline stores no
   quote.

7. **The defaults leave people out.** Patients reported to have died, authors who may be under 18,
   authors with no stated role, and people whose age, sex or place is unknown when that field is
   filtered on are excluded unless the search asks for them.

8. **Data stays outside the checkout**, in `PatientPunk_data/trial_recruitment/<subreddit>/`
   (or under `PATIENTPUNK_DATA`), as AGENTS.md requires. The r/pancreaticcancer database and its
   provenance YAML are published in the private bucket at `s3://patientpunk/trials/pancreatic_cancer/`.

## Consequences

- Every value is read by a language model (LLM) and can be wrong. The result is a list to review,
  not a list to contact: open the linked post and check the quote first.
- The role step has not been checked against hand labels. Its error rate is unknown until someone
  labels a sample.
- An author who writes as both a patient and a carer gets the role most of their posts state
  (the newest on a tie). One wrong label then can't flip a person, but a patient who mostly writes
  about a relative is listed as that relative's carer.
- A carer's post that names no relation ("he passed last week") is taken to be about the patient
  they write about most.
- The transform drops a comment whose post isn't in the downloaded posts file (a reply to an older
  thread). Download posts from earlier than comments to keep more of them.
- The database and every download name real people next to what they wrote about their health.
  They stay out of the repository: the published copy is in the private bucket only, and any other
  copy stays on the machine that built it. The page is served to that machine only
  (`.streamlit/config.toml`).
- Whether and how to contact anyone (the community's rules, Reddit's terms, ethics review) is
  outside this code.
