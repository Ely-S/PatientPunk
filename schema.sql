PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ══════════════════════════════════════════════════════
-- LAYER 1: Raw social media data
-- ══════════════════════════════════════════════════════

CREATE TABLE users (
    user_id          TEXT PRIMARY KEY,
    source_subreddit TEXT NOT NULL,
    scraped_at       INTEGER NOT NULL
);

-- A user's Reddit username, kept only from a corpus made with --keep-usernames, for a study that
-- has to contact people; posts.metadata then also holds each post's link, which names its author
-- too. Apart from users, so a copy is made shareable with DROP TABLE usernames and
-- UPDATE posts SET metadata = json_remove(metadata, '$.url').
CREATE TABLE usernames (
    user_id  TEXT PRIMARY KEY REFERENCES users(user_id),
    username TEXT NOT NULL
);

CREATE TABLE posts (
    post_id    TEXT PRIMARY KEY,
    title      TEXT, 
    parent_id  TEXT REFERENCES posts(post_id),
    user_id    TEXT NOT NULL REFERENCES users(user_id),
    body_text  TEXT NOT NULL,
    flair   TEXT,
    post_date  INTEGER,
    scraped_at INTEGER NOT NULL,
    metadata   TEXT                 -- JSON: url (the post or comment on Reddit, only with usernames), score, etc.
);

CREATE INDEX idx_posts_user ON posts(user_id);
CREATE INDEX idx_posts_date ON posts(post_date);
CREATE INDEX idx_posts_parent ON posts(parent_id);

-- ══════════════════════════════════════════════════════
-- LAYER 2: Configuration
-- ══════════════════════════════════════════════════════

CREATE TABLE treatment (
    id              INTEGER PRIMARY KEY,
    canonical_name  TEXT NOT NULL COLLATE NOCASE UNIQUE,
    treatment_class TEXT,
    aliases         TEXT,   -- JSON array: ["LDN", "Revia"]
    notes           TEXT
);

CREATE INDEX idx_treatment_canonical ON treatment(canonical_name);

CREATE TABLE extraction_runs (
    run_id  INTEGER PRIMARY KEY,
    run_at  INTEGER NOT NULL,
    commit_hash TEXT NOT NULL,
    extraction_type TEXT NOT NULL,
    config  TEXT NOT NULL,  -- JSON: models, prompt, version, temperature, etc.
    finished_at INTEGER     -- set when the run's writer exits cleanly; NULL means the run did not finish
);

-- ══════════════════════════════════════════════════════
-- LAYER 3: Extracted data
-- ══════════════════════════════════════════════════════

CREATE TABLE user_profiles (
    user_id    TEXT NOT NULL REFERENCES users(user_id),
    run_id     INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    age_bucket TEXT,
    age        REAL,     -- years at the user's newest post; a stated range or decade gives its midpoint ("late 30s" -> 37.5)
    sex        TEXT,     -- female, male or non-binary, normalized from sex_stated
    sex_stated TEXT,     -- the author's own words, every value of a multi-value answer kept (#214)
    location   TEXT,     -- "country / state", one spelling per country and US state ("United States / Texas")
    city       TEXT,     -- where the author says they live, not where they travelled for care
    ever_minor INTEGER,  -- 1 if any age claim was under 18 when written (a range by its youngest age), 0 if none, NULL without an age claim
    PRIMARY KEY (user_id, run_id)
);

CREATE TABLE conditions (
    condition_id   INTEGER PRIMARY KEY,
    run_id         INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    user_id        TEXT NOT NULL REFERENCES users(user_id),
    post_id        TEXT REFERENCES posts(post_id),
    condition_type TEXT NOT NULL CHECK (condition_type IN ('illness', 'symptom')),
    condition_name TEXT NOT NULL,  -- lower case; one name for common aliases ("LC" -> "long covid")
    diagnosed_at   TEXT,
    resolved_at    TEXT,
    severity       TEXT,           -- mild, moderate, severe or resolved, as the post states it; NULL if it doesn't
    evidence       TEXT            -- the author's words, for observations read from one post (#220)
);

CREATE INDEX idx_cond_user ON conditions(user_id);
CREATE INDEX idx_cond_name ON conditions(condition_name COLLATE NOCASE);
CREATE INDEX idx_cond_run  ON conditions(run_id);
CREATE INDEX idx_cond_post ON conditions(post_id);

-- A treatment a post names itself (the treatment pipeline's drugs_direct), whether or not the author
-- used it: a carer names the patient's treatment, and advice names someone else's. A post that only
-- asks questions ("has anyone tried LDN?") names none, as extraction drops it. A
-- treatment_reports row is the author's own use. Like treatment, which it refers to, it is rebuilt by
-- each canonicalization (utilities.db.replace_mentions) rather than kept per run: a rerun replaces
-- the rows of the posts it covers.
CREATE TABLE treatment_mentions (
    post_id TEXT NOT NULL REFERENCES posts(post_id),
    drug_id INTEGER NOT NULL REFERENCES treatment(id),
    PRIMARY KEY (post_id, drug_id)
);

CREATE TABLE treatment_reports (
    report_id       INTEGER PRIMARY KEY,
    run_id          INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    post_id         TEXT NOT NULL REFERENCES posts(post_id),
    user_id         TEXT REFERENCES users(user_id),
    drug_id         INTEGER NOT NULL REFERENCES treatment(id),
    sentiment       TEXT NOT NULL,
    signal_strength TEXT NOT NULL,
    side_effects    TEXT              -- JSON array of {effect, severity} objects, or NULL if none
);

CREATE INDEX idx_tr_post ON treatment_reports(post_id);
CREATE INDEX idx_tr_drug ON treatment_reports(drug_id);
CREATE INDEX idx_tr_user ON treatment_reports(user_id);
CREATE INDEX idx_tr_run  ON treatment_reports(run_id);

-- The per-report steps (doses, effects) append: every run's rows are kept, like treatment_reports.
-- A run records here each report it processed, including those it found nothing for, so the
-- _latest views below select each report's rows from its newest processing run and a run that
-- found nothing retracts older rows without deleting them. Written by utilities.db.ReportWriter.
CREATE TABLE report_runs (
    run_id    INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    report_id INTEGER NOT NULL REFERENCES treatment_reports(report_id),
    PRIMARY KEY (run_id, report_id)
);
CREATE INDEX idx_rr_report ON report_runs(report_id);

-- One row per stated dose or explicit route without an amount, per treatment report.
-- Written by src/run_dose_pipeline.py after the sentiment pipeline; amounts are
-- stored as stated (a range keeps low and high) with the sentence they came from.
CREATE TABLE report_doses (
    dose_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES treatment_reports(report_id),
    run_id    INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    ordinal   INTEGER NOT NULL,
    low       REAL,                   -- low/high are both NULL only for an explicit route without an amount
    high      REAL,
    unit      TEXT,                   -- as the author wrote it (mg, mL, IU, drops, capsules...); NULL for a bare number
    route     TEXT,
    outcome   TEXT CHECK (outcome IN ('positive', 'negative', 'neutral', 'unclear')),
    quote     TEXT
);
CREATE INDEX idx_rd_report ON report_doses(report_id);
-- Each report's rows from its newest dose run (report_runs); none when that run found no dose.
CREATE VIEW IF NOT EXISTS report_doses_latest AS
    SELECT d.* FROM report_doses d
    WHERE d.run_id = (
        SELECT MAX(rr.run_id) FROM report_runs rr JOIN extraction_runs r ON r.run_id = rr.run_id
        WHERE rr.report_id = d.report_id AND r.extraction_type = 'report_doses'
    )
      AND d.report_id = (  -- and only for each post's latest treatment report (a reclassified post gets a new report)
        SELECT MAX(tr2.report_id) FROM treatment_reports tr2 JOIN treatment_reports tr ON tr.report_id = d.report_id
        WHERE tr2.post_id = tr.post_id AND tr2.drug_id = tr.drug_id
    );

-- One row per effect the author says the drug had on them, per treatment report.
-- Written by src/run_effects_pipeline.py after the dose step; an effect the author ties
-- to a stated dose points at that report_doses row.
CREATE TABLE report_effects (
    effect_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id   INTEGER NOT NULL REFERENCES treatment_reports(report_id),
    run_id      INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    ordinal     INTEGER NOT NULL,
    domain      TEXT NOT NULL,       -- one of the run's domain list, recorded in extraction_runs.config
    symptom     TEXT NOT NULL,       -- the author's own words for what changed
    direction   TEXT NOT NULL CHECK (direction IN ('improved', 'worsened', 'no_change', 'mixed')),
    severity    TEXT CHECK (severity IN ('mild', 'moderate', 'severe', 'life_threatening')),  -- only when the author states it; NULL means unspecified, not mild
    attribution TEXT NOT NULL CHECK (attribution IN ('target', 'stack', 'unclear', 'other compound')),
    quote       TEXT NOT NULL,       -- verbatim sentence from the post
    dose_id     INTEGER REFERENCES report_doses(dose_id)  -- NULL unless the author ties the effect to a stated dose; the dose row's own run_id says which dose run it came from
);
CREATE INDEX idx_re_report ON report_effects(report_id);
-- Each report's rows from its newest effects run (report_runs); none when that run found no effect.
CREATE VIEW IF NOT EXISTS report_effects_latest AS
    SELECT e.* FROM report_effects e
    WHERE e.run_id = (
        SELECT MAX(rr.run_id) FROM report_runs rr JOIN extraction_runs r ON r.run_id = rr.run_id
        WHERE rr.report_id = e.report_id AND r.extraction_type = 'report_effects'
    )
      AND e.report_id = (  -- and only for each post's latest treatment report (a reclassified post gets a new report)
        SELECT MAX(tr2.report_id) FROM treatment_reports tr2 JOIN treatment_reports tr ON tr.report_id = e.report_id
        WHERE tr2.post_id = tr.post_id AND tr2.drug_id = tr.drug_id
    );

-- Each user's profile from their newest demographics run; rows from CSV loads never count.
CREATE VIEW IF NOT EXISTS user_profiles_latest AS
    SELECT up.* FROM user_profiles up
    WHERE up.run_id = (
        SELECT MAX(up2.run_id) FROM user_profiles up2 JOIN extraction_runs r ON r.run_id = up2.run_id
        WHERE up2.user_id = up.user_id AND r.extraction_type = 'demographics'
    );

-- A demographics run records here each post it read (so does a patient_role run), including
-- those with no claims, so demographic_claims_latest takes each post's claims from its newest
-- reading run and a re-read that finds nothing retracts older claims without deleting them.
CREATE TABLE post_runs (
    run_id  INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    post_id TEXT NOT NULL REFERENCES posts(post_id),
    PRIMARY KEY (run_id, post_id)
);
CREATE INDEX idx_pr_post ON post_runs(post_id);

-- One value a post states about its author (posts.user_id), with the words it came from. Ages are
-- kept as stated ("29"), not as decades; src/resolve_demographics.py turns claims into user_profiles rows.
CREATE TABLE demographic_claims (
    run_id   INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    post_id  TEXT NOT NULL REFERENCES posts(post_id),
    field    TEXT NOT NULL CHECK (field IN ('age', 'sex', 'country', 'state', 'city')),
    value    TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY (run_id, post_id, field)
);

-- One value a post states about the patient it is about, with the words it came from, read by
-- extract_demographics_conditions.py --patient-role. role is 'patient' (the author has the illness)
-- or 'carer' (someone the author knows has it). For a carer, relation, age and sex describe that
-- person, deceased says they have died, and each condition is an illness they have; the author's
-- own details stay in demographic_claims and conditions. post_runs records each post a
-- patient_role run read.
CREATE TABLE patient_claims (
    run_id   INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    post_id  TEXT NOT NULL REFERENCES posts(post_id),
    field    TEXT NOT NULL CHECK (field IN ('role', 'relation', 'deceased', 'age', 'sex', 'condition')),
    value    TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY (run_id, post_id, field, value)
);

-- The posts each demographics run read: the rule behind "a post's newest demographics read" below and
-- in src/extract_demographics_conditions.py and src/resolve_demographics.py.
CREATE VIEW IF NOT EXISTS demographics_post_runs AS
    SELECT pr.run_id, pr.post_id FROM post_runs pr JOIN extraction_runs r ON r.run_id = pr.run_id
    WHERE r.extraction_type = 'demographics';

-- The posts each patient_role run read (--patient-role), as demographics_post_runs is for demographics.
CREATE VIEW IF NOT EXISTS patient_role_post_runs AS
    SELECT pr.run_id, pr.post_id FROM post_runs pr JOIN extraction_runs r ON r.run_id = pr.run_id
    WHERE r.extraction_type = 'patient_role';

-- Each post's claims from its newest demographics run (post_runs); none when that run found nothing.
CREATE VIEW IF NOT EXISTS demographic_claims_latest AS
    SELECT c.* FROM demographic_claims c
    WHERE c.run_id = (
        SELECT MAX(run_id) FROM demographics_post_runs WHERE post_id = c.post_id
    );

-- Each post's conditions from its newest demographics read (post_runs), so a re-read that no longer
-- finds a condition retracts it. Rows without a post (older per-user runs, CSV loads) never count (#220).
CREATE VIEW IF NOT EXISTS condition_observations AS
    SELECT c.*, p.post_date FROM conditions c JOIN posts p ON p.post_id = c.post_id
    WHERE c.run_id = (
        SELECT MAX(run_id) FROM demographics_post_runs WHERE post_id = c.post_id
    );

-- One row per user and condition: its type from the newest observation, the newest severity a post
-- stated (so "resolved" shows a condition that has gone), when it was first and last mentioned, and
-- in how many posts. A condition mentioned again after it was resolved is back, with its severity
-- unknown (NULL). An undated post sorts before every dated one, so a dated mention after a "resolved"
-- in an undated post is back too. Conditions change, so analysis can weigh last_seen and severity.
CREATE VIEW IF NOT EXISTS conditions_latest AS
    SELECT user_id, condition_name, condition_type,
           CASE WHEN severity = 'resolved' AND last_seen > COALESCE(stated_at, -1) THEN NULL ELSE severity END AS severity,
           first_seen, last_seen, n_posts FROM (
        SELECT user_id, condition_name,
            FIRST_VALUE(condition_type) OVER newest AS condition_type,
            FIRST_VALUE(severity) OVER stated AS severity,
            FIRST_VALUE(post_date) OVER stated AS stated_at,
            MIN(post_date) OVER mentions AS first_seen,
            MAX(post_date) OVER mentions AS last_seen,
            COUNT(*) OVER mentions AS n_posts,
            ROW_NUMBER() OVER newest AS n
        FROM condition_observations
        WINDOW mentions AS (PARTITION BY user_id, condition_name),
               stated AS (PARTITION BY user_id, condition_name ORDER BY severity IS NULL, post_date DESC, post_id DESC),
               newest AS (PARTITION BY user_id, condition_name ORDER BY post_date DESC, post_id DESC)
    ) WHERE n = 1;

-- ══════════════════════════════════════════════════════
-- Extracted variables (EAV)
-- ══════════════════════════════════════════════════════
-- One row per non-empty extracted cell from records.csv, including the
-- inductively-discovered variables.  load_extractions() maps a fixed set of
-- demographic/condition columns into user_profiles/conditions; this table keeps
-- the FULL wide variable matrix queryable.  Loaded by db.load_variables().
-- (The wide, one-column-per-variable `unified` table that load_db.py also builds
--  is data-driven -- created by pandas to_sql(), not declared here.)
CREATE TABLE variables (
    variable_id INTEGER PRIMARY KEY,
    run_id  INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    user_id TEXT NOT NULL REFERENCES users(user_id),
    post_id TEXT,                 -- no FK: user-history records have no single post
    field   TEXT NOT NULL,
    value   TEXT NOT NULL         -- raw cell text; multi-values keep " | "
);

CREATE INDEX idx_var_user  ON variables(user_id);
CREATE INDEX idx_var_field ON variables(field);
CREATE INDEX idx_var_run   ON variables(run_id);
