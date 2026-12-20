-- Data quality checks 2 to 7, 9 and 10. Safe to run again after every load.
-- Check 1 runs inside load_raw.py. Check 8 is done by hand.

-- 1. The control register: what each control is, who owns it, what happens if it fails
CREATE TABLE IF NOT EXISTS control.control_register (
    check_id   int PRIMARY KEY,
    check_name text NOT NULL,
    check_type text NOT NULL,
    owner      text NOT NULL,
    frequency  text NOT NULL,
    threshold  text NOT NULL,
    on_failure text NOT NULL
);
INSERT INTO control.control_register VALUES
(1, 'Rows loaded equal rows in file', 'Completeness', 'Data analyst', 'Every load', 'No difference', 'Log the rows, find the cause, reload'),
(2, 'Company number is never blank', 'Completeness', 'Data analyst', 'Every load', '0 open failures', 'Stop: the record cannot be identified'),
(3, 'Company number is unique', 'Uniqueness', 'Data analyst', 'Every load', '0 open failures', 'Stop: matches could be counted twice'),
(4, 'Company number has 8 letters or digits', 'Validity', 'Data analyst', 'Every load', '0 open failures', 'Check the record on the Companies House website'),
(5, 'Incorporation date is present and not in the future', 'Validity', 'Data analyst', 'Every load', '0 open failures', 'Check the record on the Companies House website'),
(6, 'Company status is in the approved list', 'Validity', 'Data analyst', 'Every load', '0 open failures', 'Agree a group for the new status, add it to status_map'),
(7, 'Source file is not older than its limit', 'Timeliness', 'Data analyst', 'Every load', 'max_age_days in source_register', 'Download a new file before making decisions'),
(8, 'Sampled warnings match the FCA website', 'Accuracy', 'Data analyst', 'Monthly', '10 of 10 match', 'Find the cause, review the source'),
(9, 'Company rows in raw equal rows in clean', 'Consistency', 'Data analyst', 'Every load', 'No difference', 'Stop: cleaning has lost or added companies'),
(10, 'Every warning and sanction has a usable name', 'Completeness', 'Data analyst', 'Every load', '0 open failures', 'Review by hand: it cannot be matched by name')
ON CONFLICT (check_id) DO NOTHING;

-- 2. Collect every failing record in one place
DROP TABLE IF EXISTS failing;
CREATE TEMP TABLE failing AS
SELECT 2 AS check_id, 'companies' AS source_name, companyname AS record_ref,
       'Company number is blank' AS issue, companyname AS detail
FROM raw.companies WHERE trim(companynumber) = ''
UNION ALL
SELECT 3, 'companies', companynumber, 'Number appears ' || count(*) || ' times', min(companyname)
FROM raw.companies GROUP BY companynumber HAVING count(*) > 1
UNION ALL
SELECT 4, 'companies', company_number, 'Not 8 letters or digits', company_name
FROM clean.companies WHERE company_number !~ '^[A-Z0-9]{8}$'
UNION ALL
SELECT 5, 'companies', company_number, 'Incorporation date missing or in the future: '
       || COALESCE(incorporation_date::text, 'missing'), company_name
FROM clean.companies WHERE incorporation_date IS NULL OR incorporation_date > current_date
UNION ALL
SELECT 6, 'companies', company_number, 'Unknown status: ' || COALESCE(status_raw, 'blank'), company_name
FROM clean.companies WHERE status_group = 'Unmapped'
UNION ALL
SELECT 10, 'fca_warnings', warning_id, 'No usable name after cleaning', name_raw
FROM clean.warnings w
WHERE NOT EXISTS (SELECT 1 FROM clean.warning_names n WHERE n.warning_id = w.warning_id)
UNION ALL
SELECT 10, 'sanctions', unique_id, 'No usable name after cleaning', designation_type
FROM clean.sanctions s
WHERE NOT EXISTS (SELECT 1 FROM clean.sanction_names n WHERE n.unique_id = s.unique_id);

-- 3. Log new failures once. Ones already reviewed keep their decision.
INSERT INTO control.exception_log
    (load_id, check_id, source_name, record_ref, issue, record_detail)
SELECT (SELECT max(load_id) FROM control.load_log l WHERE l.source_name = f.source_name),
       f.check_id, f.source_name, f.record_ref, f.issue, f.detail
FROM failing f
WHERE NOT EXISTS (
    SELECT 1 FROM control.exception_log e
    WHERE (e.check_id, e.source_name, e.record_ref) = (f.check_id, f.source_name, f.record_ref));

-- 4. Save the results. A check passes when every failure has been reviewed and accepted.
INSERT INTO control.dq_result (check_id, check_name, source_name, expected, actual, passed)
SELECT c.check_id, r.check_name, c.source_name, '0 open failures',
       count(f.record_ref) FILTER (WHERE e.exception_id IS NULL) || ' open, '
       || count(e.exception_id) || ' accepted',
       count(f.record_ref) FILTER (WHERE e.exception_id IS NULL) = 0
FROM (VALUES (2, 'companies'), (3, 'companies'), (4, 'companies'), (5, 'companies'),
             (6, 'companies'), (10, 'fca_warnings'), (10, 'sanctions')) AS c(check_id, source_name)
JOIN control.control_register r USING (check_id)
LEFT JOIN failing f USING (check_id, source_name)
LEFT JOIN control.exception_log e
       ON (e.check_id, e.source_name, e.record_ref) = (f.check_id, f.source_name, f.record_ref)
      AND e.status = 'Accepted'
GROUP BY c.check_id, r.check_name, c.source_name;

-- Check 7: how old is each file? The sanctions file has no date we keep,
-- so we use the newest change inside it. That can look older than the file is.
INSERT INTO control.dq_result (check_id, check_name, source_name, expected, actual, passed)
SELECT 7, r.check_name, a.source_name, 'At most ' || s.max_age_days || ' days old',
       COALESCE(current_date - a.file_date || ' days old', 'date not found'),
       COALESCE(current_date - a.file_date <= s.max_age_days, false)
FROM (
    SELECT 'companies' AS source_name,
           (SELECT substring(_file_name FROM '\d{4}-\d{2}-\d{2}')::date
            FROM raw.companies LIMIT 1) AS file_date
    UNION ALL
    SELECT 'fca_warnings', (SELECT max(left(last_seen, 10))::date FROM raw.fca_warnings)
    UNION ALL
    SELECT 'sanctions', (SELECT max(to_date(NULLIF(trim(last_updated), ''), 'DD/MM/YYYY'))
                         FROM raw.sanctions)
) a
JOIN control.source_register s USING (source_name)
JOIN control.control_register r ON r.check_id = 7;

-- Check 9: did cleaning lose or add any company?
INSERT INTO control.dq_result (check_id, check_name, source_name, expected, actual, passed)
SELECT 9, r.check_name, 'companies', x.raw_rows::text, x.clean_rows::text, x.raw_rows = x.clean_rows
FROM (SELECT (SELECT count(*) FROM raw.companies)   AS raw_rows,
             (SELECT count(*) FROM clean.companies) AS clean_rows) x
JOIN control.control_register r ON r.check_id = 9;

-- 5. Scorecard: the latest result of every check
SELECT DISTINCT ON (check_id, source_name)
       check_id, check_name, source_name, expected, actual,
       CASE WHEN passed THEN 'PASS' ELSE 'FAIL' END AS result
FROM control.dq_result
ORDER BY check_id, source_name, run_at DESC, result_id DESC;
