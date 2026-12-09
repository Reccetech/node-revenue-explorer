# Live verification of the daily ledger

A repeatable, end-to-end accuracy check. It asks the tool for real reports on
a set of nodes and date ranges, then recomputes every number in them
independently from the public mirror node and compares.

```bash
python live_verification/verify_ledger.py
```

It exits 0 if every check passed and 1 if anything didn't, so it can gate a
release. Results, including every generated CSV/HTML report, go to
`live_verification/results/<timestamp>_seed<seed>/` (git-ignored); start
with `summary.md`.

This needs the internet and the live mainnet mirror node, which is why it
lives here and not in `tests/`. The unit tests stay fully offline.

## What gets run

- **3 fixed regression cases**, run every time:
  - the 0.0.4 day in August 2026 when the whole balance was moved out;
  - the regime B cutover (2026-02-19), when node fees switched to a daily
    payout;
  - a month/quarter boundary.
- **6 random cases** (`--cases N`): a random node from the live address
  book, with a random range of 1–3 days (`--max-days`) within the year
  before `--anchor`.

The random cases come from a seeded generator over a fixed date window, so
the same `--seed` (default `20261208`) always picks the same cases. To test
something new, change the seed (`--seed 7`). To re-check one case, pass
`--case 0.0.4:2026-08-16:2026-08-19` (repeatable; the end date is exclusive,
same as the CLI).

## How each report is checked

The tool is run through its real command line (`run_tool.py` wraps
`cli.main`), with its cache and report folder pointed at a throwaway
directory. That way your own `.cache/` is never read or changed, and a stale
cache can't hide a bug.

1. **Cold vs. cached:** the report is generated twice, first with an empty
   cache and then from the cache it just filled. Both CSVs must be
   byte-identical.
2. **Outputs agree:** the HTML table, the HTML report's "Download CSV" and
   "Copy table" data, and the `--csv` file must contain exactly the same
   rows. Every cell must be a bare number (no units, `$` or thousands
   separators) so it pastes cleanly into a spreadsheet.
3. **Every number vs. an independent answer key** (`reference.py`, which
   shares no code with the tool):

| Column | Tool's method | Reference method | Must match |
|---|---|---|---|
| Incoming / Outgoing | balance change + debit scan | full scan of every transaction that day, summing each one's net effect | exactly, to the tinybar |
| Net | close − previous close | reference incoming − outgoing | exactly |
| Balance | snapshot *before* midnight + later transfers | snapshot *after* midnight − earlier transfers | exactly |
| HBAR Price | on-chain rate at 23:59:59 UTC | same rate, re-parsed independently | to 5 decimals |
| Daily Income | net × price | reference net × reference price | within half a cent |
| Total row | sums | sums of the reference values | exactly (USD within half a cent) |

The reference also checks itself: each day's balance change must equal that
day's scanned flows, so a mistake in the answer key shows up too.

## Cost

The reference deliberately takes the slow path, downloading every
transaction in the range. Quiet days take seconds. Busy days are slower,
e.g. days before 2026-02-19, when every transaction paid the node a small
fee.
