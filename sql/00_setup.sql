-- Run once, inside the payee_check database.
CREATE SCHEMA raw;        -- exact copy of each source file
CREATE SCHEMA clean;      -- correct types, standard names
CREATE SCHEMA trusted;    -- final tables used for decisions
CREATE SCHEMA control;    -- evidence that the data was checked
CREATE EXTENSION pg_trgm; -- scores how similar two names are
