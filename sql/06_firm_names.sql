-- Step 4: one searchable table of names from all three sources.
-- Run after 04_clean.sql and 05_checks.sql. Running it again empties match_pairs;
-- your labels are safe in data/label_pairs.csv and can be imported again.

-- 1. Remove legal endings, so 'ROSE AND CRANFIELD' can match 'ROSE AND CRANFIELD LTD'
CREATE OR REPLACE FUNCTION clean.core_key(name_key text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(NULLIF(regexp_replace(name_key,
        '(^| )(AND CO|CO|COMPANY|LTD|PLC|LLP|LP|LLC|INC|CORP|CIC|GMBH|SARL|SA|BV)( (AND CO|CO|COMPANY|LTD|PLC|LLP|LP|LLC|INC|CORP|CIC|GMBH|SARL|SA|BV))*$',
        ''), ''), name_key)
$$;

-- 2. firm_names: one row is one name from one source
DROP TABLE IF EXISTS trusted.match_pairs, trusted.firm_names;
CREATE TABLE trusted.firm_names AS
SELECT 'company' AS source, company_number AS source_id, name, name_type,
       name_key, clean.core_key(name_key) AS core_key
FROM clean.company_names
UNION ALL
SELECT 'warning', warning_id, name, name_type, name_key, clean.core_key(name_key)
FROM clean.warning_names
UNION ALL
SELECT 'sanction', n.unique_id, n.name, n.name_type, n.name_key, clean.core_key(n.name_key)
FROM clean.sanction_names n
JOIN clean.sanctions s USING (unique_id)
WHERE s.designation_type <> 'Ship';                       -- a ship cannot be paid

-- 3. Indexes: one for exact matches, two for similar names
CREATE INDEX firm_names_core ON trusted.firm_names (core_key);
CREATE INDEX firm_names_company_trgm ON trusted.firm_names
    USING gin (core_key gin_trgm_ops) WHERE source = 'company';
CREATE INDEX firm_names_risk_trgm ON trusted.firm_names
    USING gin (core_key gin_trgm_ops) WHERE source <> 'company';
ANALYZE trusted.firm_names;

-- 4. Pairs of similar names, filled by python/label_pairs.py and labelled by hand
CREATE TABLE trusted.match_pairs (
    pair_id        int PRIMARY KEY,
    warning_id     text NOT NULL,
    warning_name   text NOT NULL,
    warning_key    text NOT NULL,
    company_number text NOT NULL,
    company_name   text NOT NULL,
    company_key    text NOT NULL,
    score          real NOT NULL,                         -- trigram similarity, 0 to 1
    same_name      int CHECK (same_name IN (0, 1))        -- your label
);

-- 5. Summary. 'real name' rows answer: how many scam warnings use the exact
--    name of a live UK company?
SELECT item, value FROM (
              SELECT 1 AS n, 'firm_names rows' AS item, count(*) AS value FROM trusted.firm_names
    UNION ALL SELECT 2, 'warnings using a real name', count(DISTINCT n.warning_id)
              FROM clean.warning_names n JOIN clean.companies c USING (name_key)
    UNION ALL SELECT 3, 'real name: labelled clone', count(DISTINCT n.warning_id)
              FROM clean.warning_names n JOIN clean.companies c USING (name_key)
              JOIN clean.warnings w USING (warning_id) WHERE w.is_clone
    UNION ALL SELECT 4, 'real name: not labelled', count(DISTINCT n.warning_id)
              FROM clean.warning_names n JOIN clean.companies c USING (name_key)
              JOIN clean.warnings w USING (warning_id) WHERE NOT w.is_clone
) t ORDER BY n;
