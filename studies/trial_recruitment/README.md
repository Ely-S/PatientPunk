# Trial-recruitment search

Status: accepted, 2026-12-05; reworked 2026-12-06 to build with the main pipeline only

A trial team wants to know how many people in a patient community meet a set of eligibility
criteria (age, sex, place, conditions, treatments tried, words in their posts), and who they are,
so they can be contacted. This study searches a database the main pipeline built; it builds
nothing of its own.

## Building a community's database

Download the subreddit's posts and comments as two `.jsonl` files from the Arctic Shift download
tool (https://arctic-shift.photon-reddit.com/download-tool). From the repository root, with
`<data>` standing for `PatientPunk_data` beside the checkout (or `PATIENTPUNK_DATA`):

```
uv run python Scrapers/transform_arctic_shift.py --posts <posts.jsonl> --comments <comments.jsonl> --subreddit pancreaticcancer --keep-usernames --output <data>/trial_recruitment/pancreaticcancer/corpus.json
uv run python -c "import sqlite3, sys; sqlite3.connect(sys.argv[1]).executescript(open('schema.sql', encoding='utf-8').read())" <data>/trial_recruitment/pancreaticcancer/recruitment.db
uv run python src/import_posts.py --reddit-posts <data>/trial_recruitment/pancreaticcancer/corpus.json --output-db <data>/trial_recruitment/pancreaticcancer/recruitment.db --subreddit pancreaticcancer
uv run python src/extract_demographics_conditions.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db
uv run python src/extract_demographics_conditions.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --patient-role
uv run python src/run_sentiment_pipeline.py --db <data>/trial_recruitment/pancreaticcancer/recruitment.db --output-dir <data>/trial_recruitment/pancreaticcancer/treatments
uv run python src/utilities/provenance.py finalize --db <data>/trial_recruitment/pancreaticcancer/recruitment.db
```

- `--keep-usernames` keeps who to contact.
- `--patient-role` reads who the patient is.
- The treatment pipeline stores the treatments each post names.
- Every step but the first two records itself in `recruitment_provenance.yaml` (#253); `finalize` closes it. Fill in what it marks TODO, the two steps before the import included.
- Each model step can run with `--dry-run` first, to see what it would send.
- Each one skips what an earlier run read, so a stopped run is run again, not started over.

Twelve months of r/pancreaticcancer (40,329 posts and comments) cost $16.18 with
`deepseek/deepseek-v4.1-flash` on OpenRouter. About three quarters of that was the treatment
pipeline's personal-use prefilter.

## Searching it

From `studies/trial_recruitment`, so the page picks up `.streamlit/config.toml`:

```
uv run --group ui python run_recruitment.py pancreaticcancer --age-min 50 --condition "pancreatic cancer"
uv run --group ui streamlit run recruitment/app.py -- pancreaticcancer
```

Selecting a person opens their values with quotes and links, and a **Message** button. It opens
Reddit's own message page addressed to them with the invitation filled in, which you read and send
yourself; nothing is sent from the page. The invitation is `recruitment/invitation.txt`, editable for
the session in the sidebar. The button stays off while the text still says PLACEHOLDER. Use the
trial's approved wording, never mention what the person posted, keep the number of messages
modest, and stop on any complaint: Reddit can treat repeated unsolicited messages as spam. A
moderator-approved post or Reddit ads aimed at the community are the lower-risk routes.

## Decisions

1. **The main pipeline builds the database.** The usernames, links, treatment mentions and
   patient roles a search needs are stored by the pipeline's own steps (#251, #252), so there is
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
   written as a patient. The page calls both "treatments tried"; a switch keeps only reported use.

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
   (or under `PATIENTPUNK_DATA`), as AGENTS.md requires.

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
  They stay on the machine that built them, never in the repository or shared storage, and the
  page is served to that machine only (`.streamlit/config.toml`).
- Whether and how to contact anyone (the community's rules, Reddit's terms, ethics review) is
  outside this code.
