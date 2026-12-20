"""Run the whole process in order, and stop if the data cannot be trusted.

python python/run_all.py             loads any new files, then rebuilds everything
python python/run_all.py --reload    loads all three files again, even if unchanged
"""
import sys
import time
from datetime import datetime, timezone

import load_raw
from train_match_model import ROOT, build_word_counts, connect

# If one of these fails, names could be matched wrongly, so nothing new is published.
STOP_CHECKS = {1, 2, 3, 9}

SCORECARD = """
SELECT DISTINCT ON (check_id, source_name) check_id, check_name, source_name, actual, passed
FROM control.dq_result
ORDER BY check_id, source_name, run_at DESC, result_id DESC"""


def already_loaded(conn, source, path):
    """True if this file has not changed since we last loaded it."""
    row = conn.execute(
        """SELECT loaded_at FROM control.load_log WHERE source_name = %s AND file_name = %s
           ORDER BY load_id DESC LIMIT 1""", (source, path.name)).fetchone()
    changed = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    return row is not None and changed < row[0]


def load_files(conn, reload):
    for source, (pattern, must_have) in load_raw.SOURCES.items():
        if not reload and already_loaded(conn, source, load_raw.find_file(pattern)):
            print(f"  {source}: no new file, kept the data already loaded")
            continue
        with conn.transaction():
            load_raw.load(conn, source, pattern, must_have)


def run_sql(conn, name):
    """Each file is one transaction: it finishes completely or changes nothing."""
    with conn.transaction():
        conn.execute((ROOT / "sql" / name).read_text(encoding="utf-8"))


def step(title, action, *args):
    started = time.time()
    print(f"\n{title}", flush=True)
    action(*args)
    print(f"  done in {time.time() - started:.0f} seconds", flush=True)


def main():
    if sys.argv[1:] not in ([], ["--reload"]):
        sys.exit(__doc__)
    with connect() as conn:
        conn.autocommit = True
        step("1. Load files", load_files, conn, bool(sys.argv[1:]))
        step("2. Clean", run_sql, conn, "04_clean.sql")
        step("3. Check", run_sql, conn, "05_checks.sql")

        results = conn.execute(SCORECARD).fetchall()
        stop = [r for r in results if r[0] in STOP_CHECKS and not r[4]]
        if not stop:
            step("4. Build the name table", run_sql, conn, "06_firm_names.sql")
            step("5. Count words", build_word_counts, conn)
        step("6. Update the report views", run_sql, conn, "07_report_views.sql")

    print("\nCheck results")
    for check_id, name, source, actual, passed in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {check_id:>2}  {name} ({source}): {actual}")
    print(f"\n{sum(r[4] for r in results)} of {len(results)} passed")
    if stop:
        sys.exit("STOPPED: fix the failed check above before anyone uses the payee check.")


if __name__ == "__main__":
    main()
