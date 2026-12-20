"""Check 8: compare 10 random warnings with the FCA website, by hand.

Run from the project folder:  python python/sample_check.py
Look up each name at https://www.fca.org.uk/consumers/warning-list-unauthorised-firms
"""
from datetime import date

from train_match_model import connect

SIZE = 10
CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS control.sample_check (   -- one row is one warning looked up by hand
    sample_month text NOT NULL,
    warning_id   text NOT NULL,
    warning_name text NOT NULL,
    found_on_fca boolean NOT NULL,
    note         text,
    checked_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sample_month, warning_id)
)"""
PICK = """SELECT warning_id, name_raw FROM clean.warnings
          ORDER BY md5(warning_id || %s) LIMIT %s"""      # random, but the same 10 all month


def ask(number, name):
    while (answer := input(f"{number:>2}. {name}   found? y/n: ").strip().lower()) not in ("y", "n"):
        print("    Type y or n")
    note = input("    What did you see instead? ").strip() if answer == "n" else None
    return answer == "y", note


def main():
    month = date.today().strftime("%Y-%m")
    with connect() as conn:
        conn.execute(CREATE_TABLE)
        rows = conn.execute(PICK, (month, SIZE)).fetchall()
        conn.commit()
        print(__doc__.strip().splitlines()[-1] + "\n")
        answers = [(*row, *ask(i, row[1])) for i, row in enumerate(rows, 1)]

        for warning_id, name, found, note in answers:
            conn.execute(
                """INSERT INTO control.sample_check VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (sample_month, warning_id) DO UPDATE
                   SET found_on_fca = EXCLUDED.found_on_fca, note = EXCLUDED.note, checked_at = now()""",
                (month, warning_id, name, found, note))
            if not found:
                conn.execute(
                    """INSERT INTO control.exception_log (check_id, source_name, record_ref, issue, record_detail)
                       SELECT 8, 'fca_warnings', %(id)s, 'Not found on the FCA website: ' || %(note)s, %(name)s
                       WHERE NOT EXISTS (SELECT 1 FROM control.exception_log
                                         WHERE check_id = 8 AND record_ref = %(id)s)""",
                    {"id": warning_id, "note": note or "no note", "name": name})
        matched = sum(a[2] for a in answers)
        conn.execute(
            """INSERT INTO control.dq_result (check_id, check_name, source_name, expected, actual, passed)
               SELECT 8, check_name, 'fca_warnings', threshold, %s, %s
               FROM control.control_register WHERE check_id = 8""",
            (f"{matched} of {len(rows)} match", matched == len(rows)))
    print(f"\nSaved: {matched} of {len(rows)} match")


if __name__ == "__main__":
    main()
