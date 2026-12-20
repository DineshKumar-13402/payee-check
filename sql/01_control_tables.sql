-- Control tables: the evidence that our data was loaded and checked.
-- Run once in pgAdmin, inside the payee_check database.

CREATE TABLE control.source_register (          -- one row is one data source
    source_name       text PRIMARY KEY,
    owner             text NOT NULL,            -- who publishes it
    link              text NOT NULL,
    refresh_frequency text NOT NULL,
    reuse_terms       text NOT NULL,
    authority_for     text NOT NULL,            -- fields this source is trusted for
    max_age_days      int  NOT NULL             -- older than this means stale
);

CREATE TABLE control.load_log (                 -- one row is one file load
    load_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_name   text NOT NULL,
    file_name     text NOT NULL,
    file_encoding text NOT NULL,
    file_rows     bigint NOT NULL,              -- counted from the file
    table_rows    bigint NOT NULL,              -- counted by the database
    rejected_rows bigint NOT NULL,              -- wrong number of columns
    loaded_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE control.dq_result (                -- one row is one check on one run
    result_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    check_id    int  NOT NULL,
    check_name  text NOT NULL,
    source_name text NOT NULL,
    expected    text NOT NULL,
    actual      text NOT NULL,
    passed      boolean NOT NULL,
    run_at      timestamptz NOT NULL DEFAULT now()
);

-- Example row. Add the other two sources yourself.
INSERT INTO control.source_register VALUES (
    'sanctions',
    'UK Foreign, Commonwealth and Development Office',
    'https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv',
    'Whenever a designation changes',
    'CHECK AND FILL IN',
    'Sanctioned names, unique ID, regime',
    7
);
