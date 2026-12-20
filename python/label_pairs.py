"""Find similar name pairs, label them by hand in a CSV, then read the labels back.

python python/label_pairs.py export    finds pairs, writes data/label_pairs.csv
python python/label_pairs.py import    saves your labels to the database
"""
import csv
import hashlib
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "label_pairs.csv"

SAMPLE = 400           # warning names to search for
MIN_SCORE = 0.55       # lower finds more pairs, but each search is much slower
BANDS = [0.55, 0.65, 0.75, 0.85]  # take pairs evenly from easy and hard scores
PER_BAND = 50
WORKERS = min(8, os.cpu_count() or 1)

SAMPLE_SQL = r"""
SELECT DISTINCT ON (md5(core_key)) source_id, name, core_key
FROM trusted.firm_names
WHERE source = 'warning'
  AND length(core_key) BETWEEN 5 AND 60
  AND name ~ '\s' AND name !~* 'https?:|www\.'   -- skip web addresses
ORDER BY md5(core_key), source_id                -- random, but repeatable
LIMIT %s"""

# Exact matches are left out: a rule handles those, so no model is needed.
SEARCH_SQL = """
SELECT source_id, name, core_key, similarity(core_key, %(key)s) AS score
FROM trusted.firm_names
WHERE source = 'company' AND core_key %% %(key)s AND core_key <> %(key)s
ORDER BY score DESC, source_id
LIMIT 20"""

local = threading.local()


def connect():
    load_dotenv(ROOT / ".env")
    return psycopg.connect(host="localhost", dbname="payee_check", user="postgres",
                           password=os.environ["DB_PASSWORD"], autocommit=True)


def search(warning):
    """Find the most similar company names. Each worker keeps its own connection."""
    if not hasattr(local, "conn"):
        local.conn = connect()
        local.conn.execute(f"SET pg_trgm.similarity_threshold = {MIN_SCORE}")
    warning_id, name, key = warning
    found = local.conn.execute(SEARCH_SQL, {"key": key}).fetchall()
    return [(warning_id, name, key, *company) for company in found]


def shuffle_key(pair):
    """A repeatable 'random' order, so running this again gives the same pairs."""
    return hashlib.md5(f"{pair[2]}|{pair[5]}".encode()).hexdigest()


def choose(pairs):
    """Take up to PER_BAND pairs per score band, at most one per warning in each."""
    chosen = []
    for i, low in enumerate(BANDS):
        high = BANDS[i + 1] if i + 1 < len(BANDS) else 1.01
        used, count = set(), 0
        for pair in sorted((p for p in pairs if low <= p[6] < high), key=shuffle_key):
            if pair[2] not in used and count < PER_BAND:
                used.add(pair[2])
                chosen.append(pair)
                count += 1
        print(f"  score {low:.2f} and up: {count} pairs")
    return sorted(chosen, key=shuffle_key)


def export():
    if FILE.exists():
        sys.exit(f"{FILE.name} already exists. Delete it first if you want to start again.")
    with connect() as conn:
        warnings = conn.execute(SAMPLE_SQL, (SAMPLE,)).fetchall()
    print(f"Searching {len(warnings)} names with {WORKERS} workers")

    pairs = []
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [pool.submit(search, w) for w in warnings]
        for done, job in enumerate(as_completed(jobs), 1):
            pairs.extend(job.result())
            if done % 25 == 0 or done == len(jobs):
                print(f"  {done} of {len(jobs)} searched", flush=True)

    chosen = choose(pairs)
    with connect() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM trusted.match_pairs")
        cur.executemany(
            """INSERT INTO trusted.match_pairs
               (pair_id, warning_id, warning_name, warning_key,
                company_number, company_name, company_key, score)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            [(i, *pair) for i, pair in enumerate(chosen, 1)])

    # The score is left out on purpose, so it cannot influence your labels.
    with open(FILE, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pair_id", "name_a", "name_b", "same_name"])
        writer.writerows((i, p[1], p[4], "") for i, p in enumerate(chosen, 1))
    print(f"Wrote {len(chosen)} pairs to {FILE}")


def import_labels():
    labels, wrong = [], []
    with open(FILE, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            value = (row["same_name"] or "").strip()
            if value in ("0", "1"):
                labels.append((int(value), int(row["pair_id"])))
            else:
                wrong.append(row["pair_id"])
    if wrong:
        sys.exit(f"{len(wrong)} pairs are not 0 or 1. First few pair_id: {', '.join(wrong[:10])}")
    with connect() as conn:
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(
                "UPDATE trusted.match_pairs SET same_name = %s WHERE pair_id = %s", labels)
        total, same = conn.execute(
            """SELECT count(*), COALESCE(sum(same_name), 0)
               FROM trusted.match_pairs WHERE same_name IS NOT NULL""").fetchone()
    print(f"Saved {total} labels: {same} same, {total - same} different")


if __name__ == "__main__":
    actions = {"export": export, "import": import_labels}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    actions[sys.argv[1]]()
