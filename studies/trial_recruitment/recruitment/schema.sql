-- What the trial-recruitment search adds to a pipeline database (schema.sql); safe to run again.

-- One value a post states about the patient it is about, with the words it came from. role is
-- 'patient' (the author has the illness) or 'carer' (someone the author knows has it). For a
-- carer, relation, age and sex describe that person, deceased says they have died, and each
-- condition is an illness they have. The author's own details stay in demographic_claims and
-- conditions. post_runs records each post a patient_role run read, as for a demographics run.
CREATE TABLE IF NOT EXISTS patient_claims (
    run_id   INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    post_id  TEXT NOT NULL REFERENCES posts(post_id),
    field    TEXT NOT NULL CHECK (field IN ('role', 'relation', 'deceased', 'age', 'sex', 'condition')),
    value    TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY (post_id, field, value)
);

-- A treatment a post names itself, from the treatment pipeline's canonicalized mentions. A
-- treatment_reports row needs the author's own use, and a carer writes of the patient's treatment.
CREATE TABLE IF NOT EXISTS treatment_mentions (
    post_id TEXT NOT NULL REFERENCES posts(post_id),
    drug_id INTEGER NOT NULL REFERENCES treatment(id),
    PRIMARY KEY (post_id, drug_id)
);
