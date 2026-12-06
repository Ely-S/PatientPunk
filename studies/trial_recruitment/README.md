# Trial-recruitment search

Status: accepted, 2026-12-05

## Context

A trial team wants to know how many people in a patient community meet a set of eligibility
criteria (age, sex, place, conditions, treatments tried, words in their posts), and who they are.
The main pipeline already reads each author's own age, sex, location and conditions from their
posts, and the treatment pipeline reads the treatments they report using. Two things were missing:
a way to ask the question, and the patient's details when the author is not the patient. In a
cancer community many authors write about a parent or partner, and the demographics prompt
deliberately ignores other people.

## Decisions

1. **A recruitment database is a pipeline database plus two tables.** `build` runs the existing
   import, demographics and treatment steps unchanged, so their validation still applies, and adds
   `patient_claims` and `treatment_mentions` (`src/recruitment/schema.sql`).

2. **Who the patient is comes from a second read of each post, not a change to the demographics
   prompt.** `patient_role.txt` asks whether the author is the patient or a carer and, for a carer,
   the patient's relation, age, sex, conditions and whether the post says they have died. The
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
   written as a patient.

6. **Authors are named; evidence is linked.** The corpus comes from the Arctic Shift download
   tool's two files (`load`), or from its API (`fetch`, slower). The search is for recruiting, so each post keeps its
   author's Reddit username, beside the hash the pipeline joins on. Each value keeps the quote it
   was read from and the URL of that post (both in `posts.metadata`), so a reviewer can check it
   at the source. The role step asks the model again when a quote is not in its post; the main
   pipeline does not make that check, so its quotes can be reworded. A treatment has the link
   only: the treatment pipeline stores no quote.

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
- The database and every download name real people next to what they wrote about their health.
  They stay on the machine that built them, never in the repository or shared storage, and the
  page is served to that machine only (`.streamlit/config.toml`, run from the repository root).
- Whether and how to contact anyone (the community's rules, Reddit's terms, ethics review) is
  outside this code.
