# CLAUDE.md

Instructions for AI agents working in this repo.

## What this is

A tool council members run locally to classify what their Hedera consensus
node account earned, and from where. Read
[`docs/node-payment-model.md`](docs/node-payment-model.md) before touching
anything in `src/` — it has the full domain model (accounts, streams,
classification rules, known edge cases, and which open questions are already
resolved vs. still genuinely open). Don't re-derive or re-litigate the
"Resolved research findings" section there; treat it as settled.

## Running it

```bash
pip install -r requirements.txt
python run.py --node-account 0.0.3
python run.py --dashboard      # interactive, no server - safe to run for the user
python -m unittest discover -s tests
```

`python`/`pip` may need to be `python3`/`pip3` (common on macOS) or the `py`
launcher (if `python`/`pip` aren't on PATH on Windows) - check which actually
works on the user's machine before running these verbatim; see README.md's
Setup section for the full fallback guidance to give the user if none of
`python`, `python3`, or `py` resolve.

It talks only to the public Hedera mainnet mirror node
(`https://mainnet.mirrornode.hedera.com`, overridable via `MIRROR_URL`). No
API key, no signing, read-only.

## Ground rules

- This tool only **classifies** credits by source; it must never offer
  accounting or tax advice, or imply a category is a recommended accounting
  treatment.
- When a case is ambiguous or not expected under the current design (e.g.
  `fees_and_rewards_combined`), **flag it, don't guess**. The existing code
  follows this pattern — match it in anything new.
- Any change to `classify.py`'s rules should cite where it comes from (the
  bulletin, a specific HIP, or on-chain evidence you actually checked) —
  same standard as the "Resolved research findings" entries in the domain
  doc. Don't change classification behavior on assumption.
- Keep the tool dependency-free beyond `requests`. No build step. It must
  run with nothing but `pip install -r requirements.txt` on a plain Python
  3.9+ install, on both Windows and macOS.
- The HTML report must stay self-contained (no external CSS/JS/CDN) so it
  opens correctly offline.
- Tests run fully offline against mocked mirror node responses (see
  `tests/`) — don't add tests that require live network access. Live,
  end-to-end accuracy checks live in `live_verification/` instead
  (`python live_verification/verify_ledger.py`; seeded, so repeatable). Run it
  after any change to `ledger.py`, `mirror.py`'s balance/rate functions,
  `outgoing_by_day`, or the report/CSV formatting. Its `reference.py` must
  never import `node_revenue_explorer` - an answer key that shares the
  tool's code can't catch the tool's bugs.
- `webapp.py`'s local dashboard (`--serve`) must stay bound to `127.0.0.1`
  only. This is a local, run-it-yourself tool, not a hosted service — never
  change it to bind `0.0.0.0` or any other externally-reachable address.
- **Never run `--serve` yourself (as an agent) and tell the user it's ready
  at the printed URL.** Many agent execution environments run Bash commands
  in a sandbox whose `127.0.0.1` is not the same as the user's real machine —
  the server starts and prints a URL that looks correct, but the user's
  actual browser cannot reach it. This is not detectable from inside the
  process (a self-test from the same sandbox will falsely succeed) — found
  the hard way in this repo's own build session. **Default to `--dashboard`
  instead** (a static file with embedded data + direct-from-browser live
  fetch, no server at all) whenever the user wants something interactive —
  it has no such limitation and is safe to run on the user's behalf, same as
  any other report. Only mention `--serve` if the user specifically asks for
  it, and in that case tell them the exact command and have *them* run it in
  a terminal they control — don't run it for them and report success.
- `dashboard.py`'s `DASHBOARD_JS` contains a hand-ported copy of
  `classify.py`'s algorithm (used only for its live-fetch path, classifying
  data the browser just fetched that isn't in the embedded dataset). There is
  no automated test that runs this JS against `classify.py` in CI — this
  project has no JS runtime dependency, by design. If you change
  `classify.py`'s rules, you must hand-port the same change into
  `DASHBOARD_JS` and verify it in an actual browser (or a throwaway Node
  script, kept out of the repo) — don't let the two drift apart.
- Any code that raises `--max-workers` above the mirror.py module-load
  default of 20 must also call `mirror.configure_pool(size)` with that same
  number first. `requests.Session()` defaults to a 10-connection pool —
  silently capping real concurrency at 10 regardless of worker count is
  exactly the bug that made raising `--max-workers` look useless until this
  was found and fixed. Live-benchmarked: zero errors up to 75 concurrent
  connections against the public mirror node; diminishing returns past
  ~20-30, which is why that's the default rather than something higher.
- **The CLI/HTML report/CSV export (`ledger.py`, `render_date_range_report`,
  `csv_report.py`) is a gross daily ledger, not the classified fee/reward/
  staking breakdown** - net HBAR, day-by-day HBAR/USD price, daily income,
  incoming/outgoing, and balance, with no classification at all. This was a
  deliberate choice (some council members' accounting guidance doesn't want
  the breakdown at all - see a real member's monthly spreadsheet this was
  modeled on). The dashboard (`--dashboard`/`--serve`) is the one place both
  views coexist, behind a "View" selector (classified vs. daily ledger) so a
  council member can check either without re-running the report; don't
  collapse that choice down to one view, and don't add classification to
  the CLI/HTML/CSV path without being asked.
- **The gross ledger derives incoming from balances; it never scans
  credits.** `ledger.build_ledger` takes each day's exact closing balance
  (`mirror.balance_at_close`: nearest `/balances` snapshot + every transfer
  between it and midnight UTC), net = close − previous close, outgoing =
  `income.outgoing_by_day`, incoming = net + outgoing. Verified live to the
  tinybar against a full credit+debit scan. Don't reintroduce
  `income_by_day` into the CLI/`--serve` ledger path: a busy node (0.0.4,
  ~11k credits/day before the 2026-02-19 daily-payout cutover) took a council member's year-long run into
  endless HTTP 429 retries; the balance method does the same year in ~50s.
  A day-close balance that can't be fetched is a hard error
  (`LedgerDataUnavailable`, a RuntimeError), never a blank or a guess; a
  missing *price* leaves a blank cell plus a visible warning
  (`ledger_warnings`). Both get a second, gentler retry pass first.
- Ledger cells (HTML table, CSV, Copy table) are **bare numbers** - no
  "HBAR"/"$" suffixes or thousands separators in the cell, units in the
  header, missing = empty cell - because council members paste them
  straight into spreadsheets. All three come from `csv_report.ledger_table`;
  keep it the single source.
- `dashboard.py`'s daily ledger view has its own hand-ported debit scan
  (`fetchOutgoing`), historical exchange-rate lookup (`fetchDailyRates`),
  and historical balance lookup (`fetchDailyBalances`) - mirroring
  `income.py`'s `outgoing_by_day` and `mirror.py`'s `exchange_rate_at`/
  `balance_at` respectively, the same hand-sync obligation as `classify()`
  above. If you change any of those three Python functions, port the change
  into the matching JS function and verify it (a throwaway Node script
  comparing against the Python output for the same node/day, same as this
  feature was originally verified - don't commit the script). Note the CLI
  ledger has since moved to `balance_at_close`; the dashboard still shows
  the snapshot balance (`balance_at`), which can lag the true close by a few
  minutes of payments - porting `balance_at_close` to JS is an open item.
- `cache.py`'s `daily_rate` (HBAR/USD price) and `daily_close_balance`
  (exact day-close balance; the older snapshot-time `daily_balance` table is
  deliberately abandoned, not read) tables are node-independent/per-node single facts, not additive
  totals like `records` - once a day has settled, a historical rate or
  balance never changes, so they're cached forever once written.
  `income.outgoing_by_day`'s debit totals reuse the *same* `records`/
  `coverage` tables as credits, under a synthetic node key
  (`"debit:<account>"`) - this avoids a schema change but means any new code
  touching `cache.store`/`cache.load` by real node account must not assume
  every row it sees is a credit.
- **Don't reintroduce a pre-built/bundled data snapshot.** This was tried
  (a git-committed, periodically-regenerated pre-aggregated CSV) and
  deliberately removed once live-fetch concurrency tuning made it
  unnecessary - a fresh fetch is fast enough on its own, and a separate
  artifact just adds staleness and maintenance burden. The local cache
  (`cache.py`) is the only data-reuse layer; keep it that way unless the
  user asks for pre-caching again.

## Code map

See the "Code map" section at the end of
[`docs/node-payment-model.md`](docs/node-payment-model.md).
