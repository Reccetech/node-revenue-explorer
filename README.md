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

## Step 1: Get the code

If you don't already have this repo on your machine:

1. Go to <https://github.com/Reccetech/node-revenue-explorer> in your
   browser.
2. Click the green **Code** button, then **Download ZIP**.
3. Find the downloaded ZIP file (usually in your Downloads folder),
   right-click it, and choose **Extract All...** (Windows) or double-click
   it (macOS) to unzip it. Pick somewhere easy to find, like your Desktop —
   not your Downloads folder, so it doesn't get lost among other downloads.
4. Open the folder you just extracted. You should see a `README.md`,
   `run.py`, a `src` folder, and a few others directly inside it (if you
   instead see one single folder and nothing else, open that folder too —
   some unzip tools add an extra layer).

If you have `git` and prefer it: `git clone
https://github.com/Reccetech/node-revenue-explorer.git`.

## Step 2: Open a terminal inside that exact folder

Every command in this guide has to be typed into a terminal that is
*already sitting inside* the folder from Step 1. Opening a terminal any
other way (Start menu search, a desktop shortcut, Spotlight) puts it in some
other folder instead, usually your home folder — the commands below will
then fail with an error like `can't open file 'run.py': No such file or
directory`. If you ever see that error, it means this step needs to be
redone, not that something is broken.

**Windows**: with the folder open in File Explorer (from Step 1), hold
**Shift** and right-click in an empty area inside the folder (not on a
file). Choose **Open PowerShell window here** (or **Open in Terminal** on
Windows 11) from the menu. A terminal window opens, already in the right
place.

**macOS**: open Terminal (Spotlight → type `Terminal` → Enter), type `cd `
(with a trailing space, don't press Enter yet), then drag the extracted
folder from Finder straight onto the Terminal window — it fills in the
correct path for you. Now press Enter.

**Check you're in the right place** before going any further — type this
and press Enter:

```bash
dir
```

(On macOS, type `ls` instead.) You should see `run.py`, `README.md`,
`requirements.txt`, and a few folders in the output. If you don't, you're
in the wrong folder — go back and redo this step rather than continuing.

## Step 3: Install the one required package

In that same terminal window, run:

**Windows:**

```bash
python -m pip install -r requirements.txt
```

Using `python -m pip` (not just `pip`) matters: if your machine has more
than one Python installed, plain `pip` can silently install into a
*different* one than `python` runs — everything looks fine here, but the
next step fails with `ModuleNotFoundError: No module named 'requests'`.
`python -m pip` always installs into the exact Python that's about to run
`run.py`, so this can't happen.

If that's not recognized at all, try `py -m pip install -r requirements.txt`
instead - the `py` launcher ships with the official Windows Python installer
and finds your Python install even when `python` isn't on PATH. If neither
works, install Python from
[python.org](https://www.python.org/downloads/) (check "Add Python to PATH"
during setup) and try again.

**macOS** usually ships with `python3`, not plain `python` (that name is
sometimes taken by Python 2, or missing entirely):

```bash
python3 -m pip install -r requirements.txt
```

If that fails with "command not found," install Python from
[python.org](https://www.python.org/downloads/) or via `brew install python3`
(if you use Homebrew), then try again.

This prints a few lines ending in something like `Successfully installed
...` (or `Requirement already satisfied` if you've run it before either
way). If you instead see `ModuleNotFoundError: No module named 'requests'`
when you get to Step 4, re-run this exact command again, in the same
terminal, right before trying Step 4 again — don't run it in a different
terminal window than the one you'll run `run.py` in. The command examples
below all use `python`; swap in `python3` or `py` per the above if the plain
form doesn't work on your machine.

## Usage

Run every command below from that same terminal window from Step 2 (or a
new one reopened the same way) — not a fresh terminal opened some other
way.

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

USD values use Hedera's on-chain HBAR/USD exchange rate (fetched from the
same mirror node). The "Totals by revenue type" USD column and the daily
breakdown's "Avg HBAR Price" column use each day's own historical rate; the
headline total above them uses the current rate. All are
informational conversions, not a price quote or valuation.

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

Add `--csv ledger.csv` to a date-range report. The HTML report also has
**Download CSV** and **Copy table** buttons above the daily ledger: Copy puts
the whole table on the clipboard ready to paste into Excel or Google Sheets.
Every cell is a plain number (units are in the column headers), so it pastes
as numbers, not text.

### Check whether your node is set up to receive rewards

```bash
python run.py --node-account 0.0.3 --check-eligibility
```

### Other flags

- `--no-open` — write the HTML report but don't open a browser.
- `--sleep 0.2` — slow down requests if you hit rate limits on the public
  mirror node.
- `--resolve-boundaries` — find the exact on-chain timestamps where the fee
  payout and reward mechanisms you're reading about actually started, instead
  of relying on a release date.
- `--max-workers 30` — more concurrent connections for a live fetch (default
  20; live-benchmarked against the public mirror node up to 75 concurrent
  connections with zero errors, with diminishing returns past ~20-30).

`--basis`, `--split-rewards`, `--earned-window-hours` and `--no-progress`
are still accepted so older commands keep working, but the daily ledger
report ignores them (it has no fee/reward split and no long scan).

## Speed: cache and live fetch

The daily ledger report doesn't download individual payments. Each day's net
HBAR is the change in the account's balance from one day's close to the
next, outgoing HBAR comes from a scan of the (few) transfers out of the
account, and incoming is net plus outgoing. That's about two requests per
day, so a full year takes under a minute. Node 0.0.4 received roughly
11,000 small payments a day before 2026-02-19, when every transaction still
paid its node a fee. A full year for it now runs in ~50 seconds with no
rate-limit retries. The day-close balance is exact to the
tinybar (the mirror node's nearest balance snapshot, plus every transfer
between that snapshot and midnight UTC).

Balances, prices and outgoing totals are saved in a local cache in
`.cache/` (on this machine, from any directory), so running the same or an
overlapping range again only fetches what's new. Only finished UTC days are
cached, so a partial "today" is never frozen.

The dashboard's **classified breakdown** is different: it has to sort each
payment by type, so it does read every one. It splits the range into
day-aligned windows fetched concurrently, and a window that turns out to be
heavy splits itself further, so one busy day doesn't become one long
sequential chain. A node with heavy bot traffic is still bounded by the
mirror node's throughput (Dentons, 0.0.18, has about 2 million credits over
two months), which is why the gross ledger doesn't work this way.

## Output

Every run writes a self-contained HTML file into `reports/` — no external
CSS/JS, so it opens correctly even with no internet connection. `--csv` adds
the same data as a CSV file. Both show a **daily ledger**: for each day,
net HBAR received (the change in the account's balance, with no fee/reward/
staking split), that day's HBAR/USD price, the resulting daily income in
USD, incoming/outgoing HBAR, and the account's balance at the end of that
day (exact, as of midnight UTC) - plus a Total row. If the mirror node
doesn't return a day's price even after retrying, that cell is left blank
and a warning at the top of the report lists the day; running the report
again fills it in. This is deliberately the same shape a council
member would otherwise build by hand every month in a spreadsheet.

The price is Hedera's own on-chain HBAR/USD exchange rate, valued **on the
day each credit was received** (via the mirror node's historical
`?timestamp=` lookup) - not the rate on the day you happen to run the
report.

This is a gross figure, not a fee/reward/staking breakdown: every credit
counts, including ordinary transfers that have nothing to do with hosting
a node. For the classified breakdown (fee revenue / network reward /
staking reward / not node income / needs manual review) instead, use
`--dashboard` - its date-range report has a **View** selector
with both "Classified breakdown" and "Daily ledger (gross)", so you can
switch between the two without re-running anything.

This tool reports HBAR movements; it does not give accounting or tax
advice. Whether this gross figure or the classified breakdown is the right
basis for your financial statements is a question for your own
accountants - different council members have been given different
guidance on this.

## Running the tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

Tests run fully offline against mocked mirror node responses.

To check the daily ledger's numbers against live mainnet data, run
`python live_verification/verify_ledger.py`. It generates reports for a
repeatable set of random nodes and dates, then recomputes every figure
independently. See [`live_verification/README.md`](live_verification/README.md).

## For AI agents

See [`CLAUDE.md`](CLAUDE.md) for the domain model, code map, and known edge
cases — read it before making changes.

## License

[Apache License 2.0](LICENSE).
