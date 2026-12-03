# node-revenue-explorer

A tool to help understand Hedera Node revenue. 

A Hedera node account receives several kinds of HBAR — transaction
fees, a daily consensus node reward, a daily block node reward, staking
rewards, and ordinary transfers — all as plain HBAR into the same account.
The only way to tell them apart is to look at which account paid each
credit. This tool does that classification for you and writes the result as
an HTML report you can open in any browser.

This tool gets data from the public Hedera mainnet mirror node. 

Full background on why each credit looks the way it does is in
[`docs/node-payment-model.md`](docs/node-payment-model.md).

## Requirements

- Python 3.9 or newer, on Windows or macOS.
- Internet access to `https://mainnet.mirrornode.hedera.com`.

If you don't have Python, or aren't sure, ask your AI coding agent (Claude
Code, etc.) to check and install it if needed, then run the commands below.
You don't need to install anything else - no Node, no build tools, nothing
beyond Python itself and the one package below.

## Get the code

If you don't already have this repo on your machine:

1. Go to <https://github.com/Reccetech/node-revenue-explorer> in your
   browser.
2. Click the green **Code** button, then **Download ZIP**.
3. Find the downloaded ZIP file (usually in your Downloads folder),
   right-click it, and choose **Extract All...** (Windows) or double-click
   it (macOS) to unzip it. Pick somewhere easy to find, like your Desktop.
4. You'll now have a folder named `node-revenue-explorer-main` (or similar)
   containing this `README.md`, `run.py`, etc. All the commands below are
   run from inside that folder.

If you have `git` and prefer it: `git clone
https://github.com/Reccetech/node-revenue-explorer.git`.

## Setup

**Windows**: open the extracted folder in File Explorer, hold **Shift**,
right-click in an empty area of the folder, and choose **Open PowerShell
window here** (or **Open in Terminal**) — this puts you in the right folder
automatically. Then run:

```bash
pip install -r requirements.txt
```

If `pip` isn't recognized, try `py -m pip install -r requirements.txt`
instead - the `py` launcher ships with the official Windows Python installer
and finds your Python install even when `pip`/`python` aren't on PATH. If
neither works, install Python from
[python.org](https://www.python.org/downloads/) (check "Add Python to PATH"
during setup) and try again.

**macOS** usually ships with `python3`/`pip3`, not plain `python`/`pip` (that
name is sometimes taken by Python 2, or missing entirely). Open Terminal and
run:

```bash
python3 -m pip install -r requirements.txt
```

If that fails with "command not found," install Python from
[python.org](https://www.python.org/downloads/) or via `brew install python3`
(if you use Homebrew), then try again.

The command examples below all use `python`/`pip`; swap in `python3`/`pip3`
or `py` per the above if the plain form doesn't work on your machine.

## Usage

### Your node's revenue for the last year

```bash
python run.py --node-account 0.0.3
```

Writes `reports/0.0.3_<start>_<end>.html` and opens it in your browser.

### A specific date range

```bash
python run.py --node-account 0.0.3 --start 2026-01-01 --end 2026-11-01
```

`--start` is inclusive, `--end` is exclusive, both in UTC.

### What one transaction means for your node

```bash
python run.py --transaction-id 0.0.3-1700000000-123456789
```

If the transaction isn't related to node revenue at all, you'll see exactly:
**"Transaction not related to Node Revenue"**

### Interactive dashboard (input a node, range, or transaction ID from the page)

```bash
python run.py --dashboard
```

Writes `reports/dashboard.html` and opens it — a single self-contained page
with real input forms (node account, date presets, date range, transaction
ID). No server, no process to keep running: the page embeds whatever data is
already known (your local cache) for instant results, and for anything new it
fetches and classifies live, directly from your browser, straight from the
public mirror node. Safe for an AI agent to run on your behalf, same as any
other report — it's just a file.

How a live report fills in:

1. **Within seconds:** each day's fee payout, network reward and staking
   reward. These are one network-wide transaction per day, so a year of them
   is a handful of requests.
2. **Then, in parallel:** every individual credit to the node, mostly direct
   query payments. Busy nodes get thousands a day (one bot sends some nodes
   ~14,000 tiny payments a day), so this part can take minutes. A progress bar
   shows the estimated time left, days switch from "payouts only so far" to
   complete as they finish, and **Stop scanning** keeps everything loaded so
   far. Totals are only final once the scan completes, and the payouts found
   both ways are cross-checked automatically.

Totals also show an approximate USD value at Hedera's on-chain HBAR/USD
exchange rate (fetched from the same mirror node). This is an informational
conversion at the current rate, not the value on the day each payment was
received.

`python run.py --dashboard --node-account 0.0.3` opens the dashboard and
runs that node straight away (add `--start`/`--end` to choose the range). The
page also remembers your last selection, and its URL (`#node=...`) can be
bookmarked.

There is also `--serve`, an older alternative that starts an actual local
web server (`127.0.0.1:8765`) instead of a static file. **Only run `--serve`
yourself, directly in a terminal you control — never ask an AI agent to run
it for you.** Some agent environments execute commands in a sandbox whose
`127.0.0.1` is not your real machine's: the command prints a URL that looks
right, but your actual browser can't reach it. `--dashboard` doesn't have
this problem (there's no server to be unreachable), so prefer it unless you
have a specific reason to want `--serve`.

### Also export the numbers to CSV

Add `--csv income.csv` to either of the above.

### Check whether your node is set up to receive rewards

```bash
python run.py --node-account 0.0.3 --check-eligibility
```

### Other flags

- `--no-open` — write the HTML report but don't open a browser.
- `--split-rewards` — estimate the consensus-node vs. block-node share of the
  combined daily reward credit.
- `--basis earned` — date a reward/fee payout by the period it covers
  instead of the day it was paid (see the docs for why this matters).
- `--sleep 0.2` — slow down requests if you hit rate limits on the public
  mirror node.
- `--resolve-boundaries` — find the exact on-chain timestamps where the fee
  payout and reward mechanisms you're reading about actually started, instead
  of relying on a release date.
- `--max-workers 30` — more concurrent connections for a live fetch (default
  20; live-benchmarked against the public mirror node up to 75 concurrent
  connections with zero errors, with diminishing returns past ~20-30).
- `--no-progress` — suppress the progress bar for live fetches.

## Speed: cache and live fetch

A date-range request checks your local cache in `.cache/` first (anything
you've fetched before, on this machine, from any directory), and only
live-fetches whatever it doesn't already have. Only finished UTC days are
cached, so a partial "today" is never frozen. Only the default view (paid
basis, rewards not split) is cached; `--basis earned`, `--split-rewards` and
`--cutover-timestamp` always fetch live, so they can't corrupt later runs.

Live fetches split the range into day-aligned windows and run them
concurrently (`--max-workers`, default 20). A window that turns out to be
heavy splits itself further, so one busy day doesn't become one long
sequential chain. Measured against live mainnet: a 3-day fetch for 0.0.3 went
from ~15s to under 2s. A node with heavy bot traffic is still bounded by the
mirror node's throughput (Dentons, 0.0.18, has about 2 million credits over
two months).

## Output

Every run writes a self-contained HTML file into `reports/` — no external
CSS/JS, so it opens correctly even with no internet connection. The report
shows the inputs used, a summary by category (fee revenue / network reward /
staking reward / not node income / needs manual review), a day-by-day detail
table, and any warnings the classifier raised.

This tool classifies credits; it does not give accounting or tax advice.
How each category should be treated in your financial statements is a
question for your own accountants.

## Running the tests

```bash
pip install -r requirements.txt
python -m unittest discover -s tests
```

Tests run fully offline against mocked mirror node responses.

## For AI agents

See [`CLAUDE.md`](CLAUDE.md) for the domain model, code map, and known edge
cases — read it before making changes.

## License

[Apache License 2.0](LICENSE).
