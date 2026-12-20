"""Load the three source files into the raw schema, exactly as published.

Run from the project folder:  python python/load_raw.py
"""
import csv
import json
import os
import re
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
csv.field_size_limit(10_000_000)  # some cells hold very long text
MAX_LOGGED = 1000  # rejected rows kept as evidence, per file

# source name -> (file pattern, columns that prove we found the header row)
SOURCES = {
    "companies": ("BasicCompanyData*.csv", {"companyname", "companynumber"}),
    "sanctions": ("UK-Sanctions-List*.csv", {"unique_id", "name_6"}),
    "fca_warnings": ("targets.simple*.csv", {"id", "name"}),
}


def find_file(pattern):
    """Return the one matching file. Stop if there are none or several."""
    files = [f for f in DATA.rglob(pattern) if f.is_file()]
    if len(files) != 1:
        names = ", ".join(f.name for f in files) or "none"
        sys.exit(f"Expected 1 file like {pattern} in data, found: {names}")
    return files[0]


def find_encoding(path):
    """Use UTF-8 if the whole file is valid UTF-8, otherwise Windows-1252."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            for _ in f:
                pass
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "cp1252"


def clean_header(names):
    """' RegAddress.PostCode' becomes 'regaddress_postcode'. No duplicates."""
    result = []
    for name in names:
        base = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "column"
        new, n = base, 2
        while new in result:
            new, n = f"{base}_{n}", n + 1
        result.append(new)
    return result


def open_rows(f, must_have):
    """Skip any title lines, then return the header and the data rows."""
    reader = csv.reader(f)
    for _ in range(10):
        header = clean_header(next(reader, []))
        if must_have <= set(header):
            return header, reader
    sys.exit(f"No header row with {must_have} in the first 10 lines of {f.name}")


def can_join(previous, line, row, width):
    """True only if this line directly follows a rejected one and completes it."""
    return (previous is not None
            and line == previous["line"] + 1
            and len(previous["row"]) + len(row) - 1 == width)


def join(first, second):
    """The break fell inside one field, so glue that field back together."""
    return first[:-1] + [first[-1] + second[0]] + second[1:]


def load(conn, source, pattern, must_have):
    path = find_file(pattern)
    encoding = find_encoding(path)
    table = sql.Identifier("raw", source)
    file_rows = rejected = repaired = 0
    problems = []      # saved in the exception log
    previous = None    # the last rejected row, in case the next line completes it

    with open(path, encoding=encoding, newline="") as f, conn.cursor() as cur:
        header, rows = open_rows(f, must_have)

        # Every source column is text. Two extra columns record where it came from.
        columns = [sql.SQL("{} text").format(sql.Identifier(c)) for c in header]
        columns.append(sql.SQL("_file_name text DEFAULT {}").format(sql.Literal(path.name)))
        columns.append(sql.SQL("_loaded_at timestamptz DEFAULT now()"))
        cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(table))
        cur.execute(sql.SQL("CREATE TABLE {} ({})").format(table, sql.SQL(", ").join(columns)))

        copy_sql = sql.SQL("COPY {} ({}) FROM STDIN").format(
            table, sql.SQL(", ").join(map(sql.Identifier, header)))
        with cur.copy(copy_sql) as copy:
            for row in rows:
                if not row:
                    continue  # blank line
                file_rows += 1
                if len(row) == len(header):
                    copy.write_row(row)
                    continue

                line = rows.line_num
                if can_join(previous, line, row, len(header)):
                    joined = join(previous["row"], row)
                    copy.write_row(joined)
                    file_rows -= 1  # two lines were one record
                    rejected -= 1
                    repaired += 1
                    previous.update(
                        row=joined, status="Fixed", ref=f"file lines {line - 1} and {line}",
                        issue="One record split across two lines by a line break",
                        resolution=f"Joined: together the parts make exactly {len(header)} columns")
                    previous = None
                    continue

                rejected += 1
                previous = {"line": line, "row": row, "status": "Open", "resolution": None,
                            "ref": f"file line {line}",
                            "issue": f"{len(row)} columns found, {len(header)} expected"}
                if len(problems) < MAX_LOGGED:
                    problems.append(previous)

        table_rows = cur.execute(
            sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]
        passed = file_rows == table_rows and table_rows > 0

        load_id = cur.execute(
            """INSERT INTO control.load_log
               (source_name, file_name, file_encoding, file_rows, table_rows, rejected_rows)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING load_id""",
            (source, path.name, encoding, file_rows, table_rows, rejected)).fetchone()[0]
        cur.execute(
            """INSERT INTO control.dq_result
               (check_id, check_name, source_name, expected, actual, passed)
               VALUES (1, 'Rows loaded equal rows in file', %s, %s, %s, %s)""",
            (source, str(file_rows), str(table_rows), passed))
        cur.executemany(
            """INSERT INTO control.exception_log
               (load_id, check_id, source_name, record_ref, issue, record_detail,
                status, resolution)
               VALUES (%s, 1, %s, %s, %s, %s, %s, %s)""",
            [(load_id, source, p["ref"], p["issue"],
              json.dumps(p["row"], ensure_ascii=False), p["status"], p["resolution"])
             for p in problems])

    print(f"{source:13} file {file_rows:>9,}  table {table_rows:>9,}  "
          f"repaired {repaired:,}  rejected {rejected:,}  {'PASS' if passed else 'FAIL'}")


def main():
    load_dotenv(ROOT / ".env")
    password = os.getenv("DB_PASSWORD")
    if not password:
        sys.exit("DB_PASSWORD is missing. Add it to the .env file.")
    with psycopg.connect(host="localhost", dbname="payee_check",
                         user="postgres", password=password) as conn:
        for source, (pattern, must_have) in SOURCES.items():
            with conn.transaction():  # a failed load leaves the old table in place
                load(conn, source, pattern, must_have)


if __name__ == "__main__":
    main()
