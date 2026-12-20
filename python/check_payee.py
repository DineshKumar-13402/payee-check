"""Decide PASS, WARN or BLOCK for a payee name, and say why.

python python/check_payee.py "Propell Trading"    checks one name
python python/check_payee.py test                 measures how well the checks work
python python/check_payee.py test final           same test, on a different set of names
"""
import json
import math
import random
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from label_pairs import WORKERS
from train_match_model import ROOT, connect, make_features

SEARCH_FROM = 0.25           # the two risk lists are small, so we can search widely
ALERT_FROM = 0.70            # warn only at this score or above; see the table that 'test' prints
NEW_COMPANY_DAYS = 180       # our assumption: very new companies need care
TEST_SIZE = 200              # names in each scam test group; genuine group is double
local = threading.local()

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS trusted.payee_decision (   -- one row is one name checked once
    decision_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_type     text NOT NULL,       -- 'single' or a test group
    payee_name   text NOT NULL,
    decision     text NOT NULL CHECK (decision IN ('PASS', 'WARN', 'BLOCK')),
    reasons      text NOT NULL,
    matched_name text,
    match_source text,
    match_score  real,
    company_number text,
    data_caution text,
    decided_at   timestamptz NOT NULL DEFAULT now()
)"""


class Model:
    """The trained model, read from the file that train_match_model.py saved."""

    def __init__(self):
        saved = json.loads((ROOT / "docs" / "match_model.json").read_text())
        self.__dict__.update(saved)

    def probability(self, features):
        z = self.intercept + sum(
            w * (f - m) / s for w, f, m, s in zip(self.weights, features, self.mean, self.scale))
        return 1 / (1 + math.exp(-z))


MODEL = Model()


def connection():
    if not hasattr(local, "conn"):
        local.conn = connect()
        local.conn.autocommit = True
        local.conn.execute(f"SET pg_trgm.similarity_threshold = {SEARCH_FROM}")
        local.companies = local.conn.execute("SELECT count(*) FROM clean.companies").fetchone()[0]
    return local.conn


def gather(payee):
    """Collect the facts about one name. No decision is made here."""
    conn = connection()
    name_key, core_key = conn.execute(
        "SELECT clean.name_key(%s), clean.core_key(clean.name_key(%s))", (payee, payee)).fetchone()
    if not core_key:
        return None

    risks = conn.execute(
        """SELECT source, source_id, name, core_key, similarity(core_key, %(k)s)
           FROM trusted.firm_names
           WHERE source <> 'company' AND core_key %% %(k)s""", {"k": core_key}).fetchall()
    words = {w for r in risks for w in r[3].split()} | set(core_key.split())
    counts = dict(conn.execute(
        "SELECT word, companies FROM clean.word_counts WHERE word = ANY(%s)", (list(words),)).fetchall())
    weight = lambda w: math.log(local.companies / (1 + counts.get(w, 0)))

    best = None                                   # strongest warning or sanction match
    for source, source_id, name, key, score in risks:
        p = 1.0 if key == core_key else MODEL.probability(make_features(core_key, key, score, weight))
        if p >= 0.2:                              # keep weak ones too, so 'test' can compare cut-offs
            rank = (key == core_key, p >= ALERT_FROM, source == "sanction", p)
            if best is None or rank > best["rank"]:
                best = {"rank": rank, "source": source, "name": name, "score": p,
                        "exact": key == core_key}

    company = conn.execute(                       # prefer the identical name, then an active one
        """SELECT c.company_number, c.company_name, c.status_group,
                  current_date - c.incorporation_date AS age_days
           FROM trusted.firm_names f JOIN clean.companies c ON c.company_number = f.source_id
           WHERE f.source = 'company' AND f.name_type = 'Current' AND f.core_key = %s
           ORDER BY (f.name_key = %s) DESC, (c.status_group = 'Active') DESC, c.company_number
           LIMIT 1""", (core_key, name_key)).fetchone()
    return {"risk": best, "company": company}


def decide(facts):
    """Turn facts into a decision. Every rule is written here, in order of severity."""
    if facts is None:
        return "WARN", ["The name cannot be read, so nothing could be checked"]
    risk, company = facts["risk"], facts["company"]
    if risk and risk["score"] < ALERT_FROM:
        risk = None                               # too weak to disturb a customer
    level, reasons = "PASS", []

    if risk and risk["source"] == "sanction":
        if risk["exact"]:
            level = "BLOCK"
            reasons.append("Same name as a sanctioned person or firm")
        else:
            level = "WARN"
            reasons.append("Similar to a sanctioned name")
    elif risk and risk["exact"] and company:
        level = "WARN"                            # genuine firm or its clone: the name cannot tell
        reasons.append("On the FCA warning list, but a live company has this name too. "
                       "Check contact details on the FCA Register")
    elif risk and risk["exact"]:
        level = "BLOCK"
        reasons.append("On the FCA warning list, and no live UK company has this name")
    elif risk:
        level = "WARN"
        reasons.append("Similar to a name on the FCA warning list")

    concerns = []
    if not company:
        concerns.append("No live UK company has this name")
    else:
        if company[2] == "Insolvency":
            concerns.append("The company is insolvent")
        elif company[2] == "Closing":
            concerns.append("The company may soon be struck off")
        if company[3] is not None and company[3] < NEW_COMPANY_DAYS:
            concerns.append(f"The company is only {company[3]} days old")
    if concerns and level == "PASS":
        level = "WARN"
    if not (level == "BLOCK" and not company):    # the block reason already says it
        reasons += concerns
    return level, reasons or ["Live UK company, no match on either list"]


def data_caution(conn):
    """If a source failed its age check, every decision must carry that caution."""
    stale = conn.execute(
        """SELECT source_name, actual FROM (
               SELECT DISTINCT ON (source_name) source_name, actual, passed
               FROM control.dq_result WHERE check_id = 7
               ORDER BY source_name, run_at DESC, result_id DESC) latest
           WHERE NOT passed""").fetchall()
    return "; ".join(f"{name} data is {age}" for name, age in stale) or None


def check(payee, run_type, caution):
    facts = gather(payee)
    level, reasons = decide(facts)
    score = facts["risk"]["score"] if facts and facts["risk"] else 0.0
    risk = facts["risk"] if score >= ALERT_FROM else None
    company = facts and facts["company"]
    connection().execute(
        """INSERT INTO trusted.payee_decision
           (run_type, payee_name, decision, reasons, matched_name, match_source,
            match_score, company_number, data_caution)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (run_type, payee, level, "; ".join(reasons), risk and risk["name"], risk and risk["source"],
         risk and risk["score"], company and company[0], caution))
    return level, reasons, risk, score


def add_typo(name, rng):
    """Make one realistic typing mistake inside a word of 4 letters or more."""
    places = [i for i in range(1, len(name) - 1)
              if name[i - 1:i + 2].isalpha() and any(i >= s and i < s + len(w) and len(w) >= 4
                 for s, w in word_starts(name))]
    if not places:
        return None
    i = rng.choice(places)
    return rng.choice([name[:i] + name[i + 1:],                          # missing letter
                       name[:i] + name[i] + name[i:],                    # doubled letter
                       name[:i] + name[i + 1] + name[i] + name[i + 2:]])  # swapped letters


def word_starts(name):
    start = 0
    for word in name.split(" "):
        yield start, word
        start += len(word) + 1


def test(sample):
    """Scam names should not pass. Genuine companies should."""
    conn = connection()
    rng = random.Random(sample)
    scams = [r[0] for r in conn.execute(          # names the model never saw in training
        r"""SELECT min(name) FROM trusted.firm_names
            WHERE source = 'warning' AND name ~ '\s' AND name !~* 'https?:|www\.'
              AND length(core_key) BETWEEN 5 AND 60
              AND core_key NOT IN (SELECT warning_key FROM trusted.match_pairs)
            GROUP BY core_key
            ORDER BY md5(core_key || %s::text)
            LIMIT %s""", (sample, TEST_SIZE * 2)).fetchall()]
    typed = [add_typo(n, rng) for n in scams[TEST_SIZE:]]
    genuine = [r[0] for r in conn.execute(        # ordinary active companies
        """SELECT company_name FROM clean.companies TABLESAMPLE SYSTEM (1) REPEATABLE (%s)
           WHERE status_group = 'Active' AND incorporation_date < current_date - %s
             AND clean.core_key(name_key) NOT IN (
                 SELECT core_key FROM trusted.firm_names WHERE source <> 'company')
           ORDER BY md5(company_number) LIMIT %s""",
        (7 if sample == "test" else 11, NEW_COMPANY_DAYS, TEST_SIZE * 2)).fetchall()]
    groups = {"test: scam name": scams[:TEST_SIZE],
              "test: scam name with typo": [n for n in typed if n],
              "test: genuine company": genuine}

    conn.execute("DELETE FROM trusted.payee_decision WHERE run_type LIKE 'test:%'")
    caution = data_caution(conn)
    scores = {}
    for run_type, names in groups.items():
        with ThreadPoolExecutor(WORKERS) as pool:
            results = list(pool.map(lambda n: check(n, run_type, caution), names))
        scores[run_type] = [r[3] for r in results]
        levels = Counter(r[0] for r in results)
        linked = sum(r[2] is not None for r in results)
        print(f"{run_type:27} {len(names)} names | PASS {levels['PASS']} | WARN {levels['WARN']} "
              f"| BLOCK {levels['BLOCK']} | matched to a list {linked}")

    print("\nWhat each cut-off would do:")
    print("  cut-off | misspelled scam names caught | genuine companies disturbed")
    for cut in (0.3, 0.4, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9):
        caught, disturbed = (sum(x >= cut for x in scores[g]) / len(scores[g])
                             for g in ("test: scam name with typo", "test: genuine company"))
        print(f"  {cut:7.2f} | {caught:28.1%} | {disturbed:27.1%}{'   <- in use' if cut == ALERT_FROM else ''}")
    print(f"\nData caution: {caution or 'none'}")


def main():
    if len(sys.argv) != 2 and sys.argv[1:] != ["test", "final"]:
        sys.exit(__doc__)
    conn = connection()
    conn.execute(CREATE_TABLE)
    if sys.argv[1] == "test":
        return test(sys.argv[-1])              # 'test' or 'final'
    level, reasons, risk, _ = check(sys.argv[1], "single", data_caution(conn))
    print(f"\n{level}: {sys.argv[1]}")
    for reason in reasons:
        print(f"  - {reason}")
    if risk:
        print(f"  Matched: {risk['name']} ({risk['source']}, {risk['score']:.2f})")
    if caution := data_caution(conn):
        print(f"  Caution: {caution}")


if __name__ == "__main__":
    main()
