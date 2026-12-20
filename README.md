# Payee name check

Can a scam firm hide behind a real company name?

This project checks the name of an investment firm before money is sent to it. It compares the name with live UK companies, FCA scam warnings and the UK sanctions list, then answers **PASS**, **WARN** or **BLOCK** and says why.

It is a personal project on public data. It is an approach to a problem banks face, not a bank's system, and it uses no bank or customer data.

## What I found

- **404 scam warnings use the exact name of a live UK company.** Only 28 of them (7%) are labelled as clones. A check that only asks "does this company exist?" would approve all 404.
- **The check caught 198 of 200 misspelled scam names** and questioned 1 of 400 genuine companies. The typing mistakes were simulated, one per name.
- **14 of 15 data check results pass.** Ten randomly picked warnings were also looked up by hand on the FCA website, and all ten were there. The failure is the copy of the FCA list: 26 days old against a limit of 7. Any name that passes must also be looked up on the FCA website.

A shared name does not mean the real company did anything wrong.

## How it works

![Data lineage](docs/lineage.png)

1. **Load** each file exactly as published, and count the rows in the file and in the table.
2. **Clean** the names into one standard form. Birth dates, ID numbers and home addresses are left behind.
3. **Check** the data with the controls below.
4. **Match** names. Exact matches use a rule. Near matches use a small logistic regression model with three measures of likeness.
5. **Decide**, and store every decision with its reason.

## Data controls

| No. | Check | Type |
|---|---|---|
| 1 | Rows loaded equal rows in file | Completeness |
| 2 | Company number is never blank | Completeness |
| 3 | Company number is unique | Uniqueness |
| 4 | Company number has 8 letters or digits | Validity |
| 5 | Incorporation date is present and not in the future | Validity |
| 6 | Company status is in the approved list | Validity |
| 7 | Source file is not older than its limit | Timeliness |
| 8 | Ten sampled warnings match the FCA website, by hand | Accuracy |
| 9 | Company rows in raw equal rows in clean | Consistency |
| 10 | Every warning and sanction has a usable name | Completeness |

If check 1, 2, 3 or 9 fails, the process stops and no new name table is published. Every failed record goes to an exception log with the decision made. The main counts were repeated in SAS: 19 of 20 match, and the one difference is explained in the [control report](docs/control_report.docx).

## Run it

You need PostgreSQL, Python 3.12 and about 15 GB of free disk space.

1. Download the three files into `data/`:
   - [Companies House company data](https://download.companieshouse.gov.uk/en_output.html), the single file, unzipped
   - [OpenSanctions copy of the FCA Warning List](https://www.opensanctions.org/datasets/gb_fca_notices/), `targets.simple.csv`
   - [UK Sanctions List](https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv)
2. Create a database called `payee_check`, then run `sql/00_setup.sql` to `sql/03_source_register.sql` once.
3. Put `DB_PASSWORD=your password` in a file called `.env`.
4. Run:

```
pip install -r requirements.txt
python python/run_all.py
python python/check_payee.py "Name to check"
```

`run_all.py` loads any new files, then rebuilds and checks everything. `sample_check.py` guides the monthly hand check.

## Limits

- The typing mistakes in the test are simulated, one per name. Real customers may make other mistakes, and the check misses more names when whole words differ.
- The model learned from 174 labelled pairs, and only 27 were true matches. An AI assistant gave the first labels using written rules, and I reviewed the borderline pairs.
- A name alone cannot separate a real firm from its clone. Those cases get a WARN, so a person can compare the phone, website and bank details with the FCA Register.

## Files

| Folder | What is in it |
|---|---|
| `sql/` | Tables, cleaning, checks and report views, numbered in order |
| `python/` | Loading, name matching, the payee check and the full run |
| `sas/` | The independent re-check |
| `docs/` | Control report, data lineage, trained model, SAS results |

## Sources

Companies House; FCA Warning List via OpenSanctions (CC BY-NC 4.0); UK Sanctions List (Open Government Licence v3.0). The data files are not in this repository.
