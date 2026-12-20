"""Write the three files that SAS needs into data/sas.

python python/export_for_sas.py
"""
import gzip

from train_match_model import ROOT, connect

FOLDER = ROOT / "data" / "sas"

# SAS gets raw company data, so it repeats the checks without relying on our cleaning.
COMPANIES = """SELECT companynumber, companyname, companystatus, incorporationdate
               FROM raw.companies"""
WARNINGS = r"""SELECT warning_id, regexp_replace(name, '\s+', ' ', 'g') AS name
               FROM clean.warning_names"""
EXPECTED = """
SELECT 'company rows' AS item, count(*) AS sql_value FROM raw.companies
UNION ALL SELECT 'unique company numbers', count(DISTINCT companynumber) FROM raw.companies
UNION ALL SELECT 'blank company numbers', count(*) FROM raw.companies WHERE trim(companynumber) = ''
UNION ALL SELECT 'company numbers not 8 characters', count(*) FROM raw.companies
          WHERE length(companynumber) <> 8
UNION ALL SELECT 'missing or future incorporation dates', count(*) FROM clean.companies
          WHERE incorporation_date IS NULL OR incorporation_date > current_date
UNION ALL SELECT 'warnings using a live company name', count(DISTINCT warning_id)
          FROM clean.warning_names JOIN clean.companies USING (name_key)
UNION ALL SELECT 'status: ' || companystatus, count(*) FROM raw.companies GROUP BY companystatus"""


def export(conn, query, path, opener):
    with opener(path, "wb") as f, conn.cursor() as cur:
        with cur.copy(f"COPY ({query}) TO STDOUT WITH (FORMAT csv, HEADER)") as copy:
            for block in copy:
                f.write(block)
    print(f"{path.name:24} {path.stat().st_size / 1e6:8.1f} MB")


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        export(conn, COMPANIES, FOLDER / "sas_companies.csv.gz", gzip.open)
        export(conn, WARNINGS, FOLDER / "sas_warnings.csv", open)
        export(conn, EXPECTED, FOLDER / "sas_expected.csv", open)


if __name__ == "__main__":
    main()
