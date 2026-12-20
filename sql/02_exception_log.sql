-- One row is one record that failed a check. Run once in pgAdmin.
CREATE TABLE control.exception_log (
    exception_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    load_id       bigint REFERENCES control.load_log (load_id),
    check_id      int  NOT NULL,
    source_name   text NOT NULL,
    record_ref    text NOT NULL,                 -- where to find the record
    issue         text NOT NULL,                 -- what is wrong
    record_detail text NOT NULL,                 -- the record as received
    status        text NOT NULL DEFAULT 'Open'
                  CHECK (status IN ('Open', 'Fixed', 'Accepted')),
    resolution    text,                          -- what was decided, and why
    raised_at     timestamptz NOT NULL DEFAULT now()
);
