-- Small summary views for Power BI. Safe to run again.
-- Power BI reads these instead of 5.7 million rows, so the dashboard stays fast.
-- Only totals are shown: no company or person is named next to a scam warning.

CREATE SCHEMA IF NOT EXISTS report;

-- Latest result of every data quality check
CREATE OR REPLACE VIEW report.scorecard AS
SELECT DISTINCT ON (d.check_id, d.source_name)
       d.check_id, d.check_name, c.check_type, d.source_name, d.expected, d.actual,
       CASE WHEN d.passed THEN 'PASS' ELSE 'FAIL' END AS result,
       c.on_failure, d.run_at::date AS checked_on
FROM control.dq_result d
JOIN control.control_register c USING (check_id)
ORDER BY d.check_id, d.source_name, d.run_at DESC, d.result_id DESC;

-- Sources: rows loaded, age and limit
CREATE OR REPLACE VIEW report.sources AS
SELECT s.source_name, s.owner, s.refresh_frequency, s.max_age_days,
       l.table_rows AS rows_loaded,
       substring(a.actual FROM '^\d+')::int AS age_days,
       a.result AS age_check
FROM control.source_register s
LEFT JOIN LATERAL (SELECT table_rows FROM control.load_log l
                   WHERE l.source_name = s.source_name
                   ORDER BY load_id DESC LIMIT 1) l ON true
LEFT JOIN report.scorecard a ON a.source_name = s.source_name AND a.check_id = 7;

-- Problems found and what was decided
CREATE OR REPLACE VIEW report.exceptions AS
SELECT e.exception_id, e.check_id, c.check_name, e.source_name, e.issue,
       e.status, e.resolution, e.raised_at::date AS raised_on
FROM control.exception_log e
JOIN control.control_register c USING (check_id);

-- Live companies by status
CREATE OR REPLACE VIEW report.company_status AS
SELECT status_group, status_raw AS status, count(*) AS companies
FROM clean.companies
GROUP BY status_group, status_raw;

-- Scam warnings whose name is identical to a live company's name.
-- One row per warning. If several companies match, the active one is used.
CREATE OR REPLACE VIEW report.name_reuse AS
SELECT row_number() OVER (ORDER BY md5(warning_id)) AS item,
       CASE WHEN is_clone THEN 'Labelled as a clone' ELSE 'Not labelled' END AS clone_label,
       status_group AS company_status,
       CASE WHEN age_years < 2 THEN 'Under 2 years' WHEN age_years < 5 THEN '2 to 4 years'
            WHEN age_years < 10 THEN '5 to 9 years' ELSE '10 years or more' END AS company_age,
       CASE WHEN age_years < 2 THEN 1 WHEN age_years < 5 THEN 2
            WHEN age_years < 10 THEN 3 ELSE 4 END AS age_order
FROM (
    SELECT DISTINCT ON (w.warning_id) w.warning_id, w.is_clone, c.status_group,
           (current_date - c.incorporation_date) / 365.25 AS age_years
    FROM clean.warning_names n
    JOIN clean.warnings w USING (warning_id)
    JOIN clean.companies c USING (name_key)
    ORDER BY w.warning_id, (c.status_group = 'Active') DESC, c.company_number
) x;

-- How the payee check performed in the latest test
CREATE OR REPLACE VIEW report.payee_test AS
SELECT CASE run_type WHEN 'test: scam name' THEN 'Scam name, typed correctly'
                     WHEN 'test: scam name with typo' THEN 'Scam name, with a typing mistake'
                     ELSE 'Genuine active company' END AS test_group,
       decision, count(*) AS names,
       count(*) FILTER (WHERE matched_name IS NOT NULL) AS matched_to_a_list
FROM trusted.payee_decision
WHERE run_type LIKE 'test:%'
GROUP BY run_type, decision;

-- Headline numbers for the cards
CREATE OR REPLACE VIEW report.headline AS
SELECT (SELECT count(*) FROM clean.companies)                                  AS companies,
       (SELECT count(*) FROM clean.warnings)                                   AS scam_warnings,
       (SELECT count(*) FROM report.name_reuse)                                AS warnings_using_a_real_name,
       (SELECT count(*) FROM report.scorecard WHERE result = 'PASS')           AS checks_passed,
       (SELECT count(*) FROM report.scorecard)                                 AS checks_total,
       (SELECT count(*) FROM control.exception_log WHERE status = 'Open')      AS open_exceptions;

SELECT * FROM report.headline;
