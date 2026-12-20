-- Build the clean layer from the raw layer. Safe to run again.
-- Raw data is never changed. Every rule below comes from profiling the data.

DROP SCHEMA IF EXISTS report CASCADE;      -- views on these tables; 07_report_views.sql builds them again
DROP TABLE IF EXISTS clean.word_counts, clean.company_names, clean.companies, clean.status_map,
                     clean.warning_names, clean.warnings,
                     clean.sanction_names, clean.sanctions;

-- 1. One standard way to write a name, so the same firm compares as equal:
--    'The Acme & Co. Limited' and 'ACME AND CO LTD' both become 'ACME AND CO LTD'
CREATE OR REPLACE FUNCTION clean.name_key(name text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT NULLIF(trim(regexp_replace(regexp_replace(regexp_replace(
        translate(regexp_replace(regexp_replace(replace(upper(name), '&', ' AND '),
                  '(HTTPS?://)?WWW\.|HTTPS?://', '', 'g'),     -- web prefixes off
                  '\.(?=[A-Z0-9]{2})', ' ', 'g'),             -- 'FIRM.COM' becomes 'FIRM COM'
                  'ÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖØÙÚÛÜÝ.''’',
                  'AAAAAACEEEEIIIINOOOOOOUUUUY'),     -- accents off; dots, apostrophes removed
        '[^A-Z0-9]+', ' ', 'g'),                      -- other symbols become a space
        '\mLIMITED\M', 'LTD', 'g'),                   -- one spelling of Limited
        '\mTHE\M ?', '', 'g')), '')                   -- 'The' adds no meaning
$$;

-- 2. Company status: 14 source values become 3 groups, with the reason recorded
CREATE TABLE clean.status_map (
    status_raw   text PRIMARY KEY,
    status_group text NOT NULL,
    reason       text NOT NULL
);
INSERT INTO clean.status_map VALUES
('active', 'Active', 'Trading normally'),
('active - proposal to strike off', 'Closing', 'May be removed from the register soon'),
('liquidation', 'Insolvency', 'Assets are being sold to pay debts'),
('in administration', 'Insolvency', 'Run by an administrator'),
('live but receiver manager on at least one charge', 'Insolvency', 'A lender has appointed a receiver'),
('voluntary arrangement', 'Insolvency', 'Agreed plan to repay debts'),
('in administration/administrative receiver', 'Insolvency', 'Run by an administrator or receiver'),
('receivership', 'Insolvency', 'Run by a receiver'),
('administration order', 'Insolvency', 'Run by an administrator'),
('administrative receiver', 'Insolvency', 'Run by a receiver'),
('in administration/receiver manager', 'Insolvency', 'Run by an administrator or receiver'),
('receiver manager / administrative receiver', 'Insolvency', 'Run by a receiver'),
('voluntary arrangement / administrative receiver', 'Insolvency', 'Repayment plan and receiver'),
('voluntary arrangement / receiver manager', 'Insolvency', 'Repayment plan and receiver');

-- 3. Companies: one row is one live company
CREATE TABLE clean.companies AS
SELECT r.companynumber                                      AS company_number,
       trim(r.companyname)                                  AS company_name,
       clean.name_key(r.companyname)                        AS name_key,
       r.companystatus                                      AS status_raw,
       COALESCE(m.status_group, 'Unmapped')                 AS status_group,
       r.companycategory                                    AS company_category,
       NULLIF(trim(r.regaddress_postcode), '')              AS postcode,
       to_date(NULLIF(trim(r.incorporationdate), ''), 'DD/MM/YYYY') AS incorporation_date,
       NULLIF(trim(r.siccode_sictext_1), '')                AS main_activity,
       r._file_name                                         AS source_file
FROM raw.companies r
LEFT JOIN clean.status_map m ON m.status_raw = lower(trim(r.companystatus));
ALTER TABLE clean.companies ADD PRIMARY KEY (company_number);

-- 4. Company names: one row is one name a company uses or used before
CREATE TABLE clean.company_names AS
SELECT company_number, company_name AS name, name_key,
       'Current' AS name_type, NULL::date AS changed_on
FROM clean.companies
UNION ALL
SELECT r.companynumber, trim(p.name), clean.name_key(p.name), 'Previous',
       to_date(NULLIF(trim(p.changed), ''), 'DD/MM/YYYY')
FROM raw.companies r
CROSS JOIN LATERAL (VALUES
    (r.previousname_1_companyname,  r.previousname_1_condate),
    (r.previousname_2_companyname,  r.previousname_2_condate),
    (r.previousname_3_companyname,  r.previousname_3_condate),
    (r.previousname_4_companyname,  r.previousname_4_condate),
    (r.previousname_5_companyname,  r.previousname_5_condate),
    (r.previousname_6_companyname,  r.previousname_6_condate),
    (r.previousname_7_companyname,  r.previousname_7_condate),
    (r.previousname_8_companyname,  r.previousname_8_condate),
    (r.previousname_9_companyname,  r.previousname_9_condate),
    (r.previousname_10_companyname, r.previousname_10_condate)
) AS p(name, changed)
WHERE trim(p.name) <> '';

-- 5. FCA warnings: one row is one warning
--    Some names hold a web link: 'Firm ([www.firm.com](https://www.firm.com))'
CREATE TABLE clean.warnings AS
SELECT id                                                         AS warning_id,
       name                                                       AS name_raw,
       (regexp_match(name, '\]\((https?://[^)\s]+)'))[1]          AS website,
       concat_ws(';', name, aliases) ~* '\mclone[sd]?\s+of\M|[(-]\s*clone[sd]?\M' AS is_clone,
       NULLIF(phones, '')                                         AS phones,
       NULLIF(emails, '')                                         AS emails,
       first_seen,
       _file_name                                                 AS source_file
FROM raw.fca_warnings;
ALTER TABLE clean.warnings ADD PRIMARY KEY (warning_id);

--    Warning names: one row is one name. Aliases are split on ';' and
--    joint names on ' / ', 't/a' or 'trading as'. A slash with no space stays, as in 'A/S' or a web address.
CREATE TABLE clean.warning_names AS
SELECT DISTINCT warning_id, name, clean.name_key(name) AS name_key, name_type
FROM (
    SELECT s.warning_id, s.name_type,
           trim(regexp_replace(part, '\s*(\(\s*clone[sd]?\M|\s-\s*clone[sd]?\M|\mclone[sd]?\s+of\M).*$', '', 'i'), ' /') AS name
    FROM (
        SELECT id AS warning_id, 'Main' AS name_type, name AS text FROM raw.fca_warnings
        UNION ALL
        SELECT id, 'Alias', a FROM raw.fca_warnings,
               regexp_split_to_table(aliases, ';') AS a
    ) s
    CROSS JOIN LATERAL (SELECT                              -- take the web link out
        regexp_replace(s.text, '\(?\s*\[([^\]]*)\]\([^)]*\)\s*\)?', '', 'g') AS no_link,
        (regexp_match(s.text, '\[([^\]]*)\]\('))[1]                          AS link_text) l
    CROSS JOIN LATERAL regexp_split_to_table(
        -- 'Clone of X' with no name of its own: the scammer is using the name X
        regexp_replace(COALESCE(NULLIF(trim(l.no_link), ''), l.link_text),
                       '^\s*clone[sd]?\s+of\s+', '', 'i'),
        '\s+/\s*|\s*/\s+|\s+t/a\s+|\s+trading as\s+', 'i') AS part
) x
WHERE clean.name_key(name) IS NOT NULL;

-- 6. Sanctions: one row is one sanctioned person, entity or ship
--    Privacy: we only check firm names, so birth dates, passport and national ID
--    numbers, gender and home addresses are deliberately NOT carried forward.
CREATE TABLE clean.sanctions AS
SELECT DISTINCT ON (unique_id)
       unique_id, designation_type, regime_name, sanctions_imposed,
       to_date(NULLIF(trim(date_designated), ''), 'DD/MM/YYYY') AS date_designated,
       _file_name AS source_file
FROM raw.sanctions
ORDER BY unique_id, (name_type = 'Primary Name') DESC;
ALTER TABLE clean.sanctions ADD PRIMARY KEY (unique_id);

--    Sanction names: one row is one different name. Source rows repeat a name
--    when only another detail, such as an address, has changed.
CREATE TABLE clean.sanction_names AS
SELECT DISTINCT unique_id, name, clean.name_key(name) AS name_key, name_type
FROM (
    SELECT unique_id, name_type,
           concat_ws(' ', NULLIF(trim(name_1), ''), NULLIF(trim(name_2), ''),
                          NULLIF(trim(name_3), ''), NULLIF(trim(name_4), ''),
                          NULLIF(trim(name_5), ''), NULLIF(trim(name_6), '')) AS name
    FROM raw.sanctions
) x
WHERE clean.name_key(name) IS NOT NULL;

-- 7. Summary: what went in and what came out
SELECT table_name, rows FROM (
              SELECT 1 AS n, 'companies' AS table_name, count(*) AS rows FROM clean.companies
    UNION ALL SELECT 2, 'companies: unmapped status', count(*) FROM clean.companies WHERE status_group = 'Unmapped'
    UNION ALL SELECT 3, 'company_names',              count(*) FROM clean.company_names
    UNION ALL SELECT 4, 'company_names: no key',      count(*) FROM clean.company_names WHERE name_key IS NULL
    UNION ALL SELECT 5, 'warnings',                   count(*) FROM clean.warnings
    UNION ALL SELECT 6, 'warnings: clones',           count(*) FROM clean.warnings WHERE is_clone
    UNION ALL SELECT 7, 'warnings: no usable name',   count(*) FROM clean.warnings w
              WHERE NOT EXISTS (SELECT 1 FROM clean.warning_names n WHERE n.warning_id = w.warning_id)
    UNION ALL SELECT 8, 'warning_names',              count(*) FROM clean.warning_names
    UNION ALL SELECT 9, 'sanctions',                  count(*) FROM clean.sanctions
    UNION ALL SELECT 10, 'sanctions: no usable name', count(*) FROM clean.sanctions s
              WHERE NOT EXISTS (SELECT 1 FROM clean.sanction_names n WHERE n.unique_id = s.unique_id)
    UNION ALL SELECT 11, 'sanction_names',            count(*) FROM clean.sanction_names
) t ORDER BY n;
