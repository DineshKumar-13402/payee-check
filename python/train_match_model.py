"""Train a small model that decides when two names are the same name.

Run from the project folder:  python python/train_match_model.py
"""
import json
import math
import os
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv
from rapidfuzz.distance import OSA   # counts two swapped letters as one mistake
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
FEATURES = ["letters_alike", "special_word_alike", "words_unmatched"]
ALERT_FROM = 0.70      # the payee check warns at this score or above; see check_payee.py test
MIN_RECALL = 0.90      # we accept extra alerts to catch at least 90% of true matches
REPEATS = 20           # repeat the test with different splits, so luck evens out


def connect():
    load_dotenv(ROOT / ".env")
    return psycopg.connect(host="localhost", dbname="payee_check", user="postgres",
                           password=os.environ["DB_PASSWORD"])


def build_word_counts(conn):
    """Count how many companies use each word. Rare words identify a firm."""
    if conn.execute("SELECT to_regclass('clean.word_counts')").fetchone()[0]:
        return
    print("Counting words in all company names...")
    conn.execute("""CREATE TABLE clean.word_counts AS
                    SELECT word, count(*) AS companies
                    FROM clean.companies, string_to_table(name_key, ' ') AS word
                    GROUP BY word""")
    conn.execute("ALTER TABLE clean.word_counts ADD PRIMARY KEY (word)")
    conn.commit()


def alike(a, b):
    """1.0 for the same word, or words with the same start such as INVEST / INVESTMENTS."""
    short, long = sorted((a, b), key=len)
    if len(short) >= 5 and long.startswith(short):
        return 1.0
    return OSA.normalized_similarity(a, b)


def make_features(key_a, key_b, score, weight):
    """Turn a pair of names into three numbers."""
    a, b = key_a.split(), key_b.split()
    best_a = {w: max(alike(w, x) for x in b) for w in a}
    best_b = {w: max(alike(w, x) for x in a) for w in b}
    special_a, special_b = max(a, key=weight), max(b, key=weight)   # the rarest words
    special = min(best_a[special_a], best_b[special_b])
    total = sum(map(weight, a)) + sum(map(weight, b))
    missing = (sum(weight(w) for w in a if best_a[w] < 0.75)
               + sum(weight(w) for w in b if best_b[w] < 0.75))
    # Trigrams handle changed word order; OSA handles typing mistakes in short names.
    letters = max(score, OSA.normalized_similarity(key_a, key_b))
    return [letters, special, missing / total]


def new_model():
    return make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced"))


def test_scores(X, y, groups):
    """Score every pair with a model that never saw that pair or its scam name."""
    total = np.zeros(len(y))
    for seed in range(REPEATS):
        folds = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=seed)
        for train, test in folds.split(X, y, groups):
            total[test] += new_model().fit(X[train], y[train]).predict_proba(X[test])[:, 1]
    return total / REPEATS


def best_cutoff(values, y):
    """The highest cut-off that still catches MIN_RECALL of the true matches."""
    for cut in sorted(set(values), reverse=True):
        if (values >= cut)[y == 1].mean() >= MIN_RECALL:
            return float(cut)


def report(name, values, cut, y):
    flagged = values >= cut
    hits = int((flagged & (y == 1)).sum())
    print(f"{name:26} cut-off {cut:.2f} | caught {hits} of {y.sum()} "
          f"| false alerts {int(flagged.sum()) - hits} of {(y == 0).sum()} "
          f"| precision {hits / flagged.sum():.0%}")


def main():
    with connect() as conn:
        build_word_counts(conn)
        pairs = conn.execute(
            """SELECT pair_id, warning_name, company_name, warning_key, company_key, score, same_name
               FROM trusted.match_pairs WHERE same_name IS NOT NULL ORDER BY pair_id""").fetchall()
        if not pairs:
            raise SystemExit("No labels found. Run label_pairs.py import first.")
        words = sorted({w for p in pairs for w in (p[3] + " " + p[4]).split()})
        counts = dict(conn.execute(
            "SELECT word, companies FROM clean.word_counts WHERE word = ANY(%s)", (words,)).fetchall())
        companies = conn.execute("SELECT count(*) FROM clean.companies").fetchone()[0]

    def weight(word):                      # rare words count more than common ones
        return math.log(companies / (1 + counts.get(word, 0)))

    X = np.array([make_features(p[3], p[4], p[5], weight) for p in pairs])
    y = np.array([p[6] for p in pairs])
    groups = np.array([p[3] for p in pairs])   # keep one scam name on one side of the split

    print(f"{len(y)} pairs: {y.sum()} same, {(y == 0).sum()} different\n")
    tested = test_scores(X, y, groups)
    trigram = np.array([p[5] for p in pairs])
    report("Simple rule (letters only)", trigram, best_cutoff(trigram, y), y)
    cut = best_cutoff(tested, y)
    report("Model (3 features)", tested, cut, y)
    report("Model at payee cut-off", tested, ALERT_FROM, y)

    print("\nTrue matches the model missed:")
    for p, s, label in zip(pairs, tested, y):
        if label == 1 and s < cut:
            print(f"  {s:.2f}  {p[1]}  |  {p[2]}")
    print("Highest false alerts:")
    wrong = sorted(((s, p) for p, s, label in zip(pairs, tested, y)
                    if label == 0 and s >= cut), key=lambda t: -t[0])
    for s, p in wrong[:8]:
        print(f"  {s:.2f}  {p[1]}  |  {p[2]}")

    final = new_model().fit(X, y)
    scaler, model = final[0], final[1]
    print("\nWhat the model learned (bigger = matters more):")
    for name, value in zip(FEATURES, model.coef_[0]):
        print(f"  {name:20} {value:+.2f}")
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "match_model.json").write_text(json.dumps({
        "features": FEATURES, "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "weights": model.coef_[0].tolist(), "intercept": float(model.intercept_[0]),
        "cutoff": cut, "pairs": len(y), "same": int(y.sum())}, indent=2))
    print("\nSaved docs/match_model.json")


if __name__ == "__main__":
    main()
