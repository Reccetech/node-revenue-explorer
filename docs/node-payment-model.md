# Node payment domain model

Condensed from the council node payment technical bulletin
(`hedera_node_account_technical_bulletin.pdf`, DRAFT v0.2, Oct 2026) - not
included in this repo (internal source material, not distributed alongside
the code). This file is the working reference for this codebase and is
self-sufficient; it doesn't assume the reader has the original bulletin.

## The core problem

A Hedera consensus node account receives every kind of credit as plain HBAR
into one account. There is no separate account for rewards or block node
income. The only way to tell streams apart is to look at **which account was
debited** in the transaction that paid the node.

## Scope

- **Credits only.** This tool classifies what a node account *receives*. The
  node account also *pays* fees whenever it's the transaction payer (for
  example, submitting its own `NodeUpdate`) - those are debits, i.e.
  expenses, and are out of scope entirely; they never appear in any report
  this tool produces.
- **HIP-406 (native staking era) onward.** The bulletin's model, and
  therefore this tool's classification rules, cover mainnet from the
  HIP-1064 reward launch (July 1, 2025) through release v0.77. Pre-staking
  node payment arrangements aren't covered.
- **Classification only, not accounting advice** (see `DISCLAIMER` in
  `html_report.py`) and **not a balance reconciliation tool** - the bulletin
  suggests opening balance + credits − debits = closing balance as an
  independent control (via `/api/v1/balances?account.id=...&timestamp=...`
  at period ends); this tool doesn't compute or check that itself.

## Network accounts

| Account | Name | Role |
|---|---|---|
| 0.0.98 | Network admin fee account | Receives the largest fee share |
| 0.0.800 | Staking reward account | Funds HIP-406 staking rewards |
| 0.0.801 | Node reward account | Funds consensus node reward (HIP-1064) and block node reward (HIP-1357) |
| 0.0.802 | Fee Collection Account | Holds fees until the daily payout (HIP-1259); accepts no deposits |

## Streams and how to recognize them

| Stream | Economic nature | Debited account | Recognize it by |
|---|---|---|---|
| `node_fee_legacy` | Fee revenue | the payer, directly | node account credited in a transaction whose `node` field is this node, **before** the regime B cutover |
| `node_fee_daily` | Fee revenue | 0.0.802 | synthetic transaction debiting 0.0.802, daily just after 00:00 UTC |
| `query_payment_direct` | Fee revenue | the query payer, directly | CRYPTOTRANSFER submitted through this node that credits it, **after** the regime B cutover — **confirmed** (see below), not a guess |
| `reward_0.0.801` | Network reward | 0.0.801 | synthetic transaction debiting 0.0.801, daily just after 00:00 UTC; may combine consensus node + block node reward |
| `reward_consensus_node` / `reward_block_node` | Network reward | 0.0.801 | estimated split of the above, via `--split-rewards` (see "Reward split heuristic" below) |
| `fees_and_rewards_combined` | **Not expected** — flag for manual review | both 0.0.802 and 0.0.801 | never auto-resolve this one |
| `staking_reward_0.0.800` | Staking reward, **not node income** | 0.0.800 | the mirror node's own `staking_reward_transfers` field |
| `other_credit` | Not node income | anything else | e.g. an operator top-up |

Classification order (see `classify.py`): staking reward is pulled out
first (it often rides inside the same transaction as a fee or reward
credit), then whichever network account was debited, then whether this node
submitted the transaction itself.

## Fee regimes over time (mainnet)

| Regime | Fee calc | Fee delivery | Starts |
|---|---|---|---|
| A | Legacy | Per transaction, direct to node | network start |
| B | Legacy | Daily payout via 0.0.802 (HIP-1259) | first credit to 0.0.802, ~Feb 25 2026 (v0.70) |
| C | Simple Fees, most transactions | Daily from 0.0.802 (HIP-1261) | v0.73, May 20 2026 |
| D | Simple Fees, everything | Daily from 0.0.802 | v0.77, Sept 29 2026 |

Only the **A → B boundary** ("the cutover") matters to this codebase's
classification logic — it decides whether a node-submitted credit is
`node_fee_legacy` or `query_payment_direct`/`other_credit`. Resolve it
on-chain (`--resolve-boundaries` / `boundaries.py`), never assume it from a
release date — release dates are when software was upgraded, not
necessarily when a feature started paying (HIP-1064 shipped in v0.61 but
stayed disabled until its July 1, 2025 launch date).

The C→D transition only changes *how much* a fee is (not how it's
classified or delivered): regimes C/D price each transaction as a node fee +
network fee + service fee (a base charge plus "extras," e.g. per-signature),
with the network fee set at 9x the node fee. The schedule is a council-set
system file (0.0.113) and can change, so don't hardcode specific dollar
figures — the daily 0.0.802 payout amount is always authoritative, never the
schedule.

## The `decline_reward` gotcha

Nodes only receive the consensus node reward (and therefore the block node
reward — see below) if their `decline_reward` flag is `false`. The protocol
default is `false` (accept), **but release v0.62.2 changed the default to
`true` (decline) for nodes that existed at network genesis — which includes
the original council nodes.** Never assume either value; read
`decline_reward` from `/api/v1/network/nodes` for the specific node (that's
what `--check-eligibility` does).

Block node reward eligibility additionally requires: a registered node
(HIP-1137) with a `BLOCK_NODE` endpoint advertising `PUBLISH`, that
registered node listed in the consensus node's
`associated_registered_nodes`, **and** the consensus node being eligible for
that period's consensus node reward. Missing consensus node reward (declined
or inactive) also forfeits the block node reward.

## Reward split heuristic

HIP-1064 pays every eligible active node the **same** consensus node reward
in a given distribution (any fee-based adjustment is averaged across all
nodes, never based on one node's own fees). So on any day where at least one
rewarded node has no eligible block node, the smallest `reward_0.0.801`
credit paid that day is the consensus-node-only amount, and anything above
it (on another node) is block node reward. See `rewards.py:split_reward`.
This can't separate the two if every rewarded node happened to be paid the
same amount that day — the code warns rather than guessing in that case.

## Resolved research findings (don't re-litigate these)

- **Query payments after the HIP-1259 cutover are confirmed to still credit
  the node account directly**, and are confirmed to be recorded as real
  on-chain transactions (not handled purely node-locally). Verified against
  the Hiero consensus node source (`QueryWorkflowImpl.java` explicitly
  submits a query's embedded payment to consensus via
  `submissionManager.submit()`) and live mainnet mirror node data on two
  different node accounts, both shortly after the Feb 2026 cutover and again
  ~8 months later post-v0.77. Only the processing fee for submitting that
  payment transfer itself flows through 0.0.802 — not the query fee. These
  credits are tiny (single-digit to low-double-digit tinybars) and can
  number in the dozens per node per day; the report aggregates them into
  daily totals rather than listing each individually, which is already how
  `income_by_day` buckets everything (by `(date, stream)`, not per
  transaction).
- **On-chain cutover points (bulletin open item #6) are confirmed, not
  assumed.** `--resolve-boundaries` was run live against mainnet
  (2026-11-30) and independently found: regime B cutover (first credit to
  0.0.802) at 2026-02-19T01:03:30 UTC, first daily fee payout the very next
  midnight (2026-02-20T00:00:01 UTC), and first reward payout at exactly
  2025-07-01T00:00:00 UTC — the HIP-1064 launch date the bulletin states.
  All three match the bulletin's own listed timeline exactly, confirming
  the classifier's hardcoded cutover constant
  (`boundaries.KNOWN_REGIME_B_CUTOVER`) on-chain rather than by assumption.

## Known edge cases the tool must surface, not hide

- **Transition day:** don't double count the first 0.0.802 daily payout
  against the legacy per-transaction credits it replaces.
- 0.0.801 below its minimum balance (1,000,000 HBAR on mainnet) can redirect
  non-reward fees there temporarily — an unusually large `reward_0.0.801`
  credit may not be pure reward.
- `fees_and_rewards_combined` is "not expected" per the bulletin — always
  flag it for manual review, never auto-resolve.
- **Forfeited fees:** if a node account can't accept its daily payout
  (deleted, or otherwise unable to receive), that node's fees are forfeited
  into the general 0.0.98/0.0.800/0.0.801 split rather than paid — a node's
  fee revenue can legitimately drop to zero for a period with no error
  anywhere. `receiverSigRequired` and hooks are ignored for this payout, so
  account settings can't block or redirect it.
- The 0.0.98/0.0.800/0.0.801 fee split fractions (commonly ~80/10/10) are
  council-set network parameters (HIP-406 `StakingRewardFeeFraction` and the
  node reward fee fraction), not fixed constants — don't assume a specific
  ratio when explaining a payout amount; the daily payout itself is always
  authoritative.
- Scale: a busy node's regime-A (legacy, per-transaction) history can mean
  thousands of mirror node calls; the mirror node paginates at 100/page.
  Respect `--sleep` on the public mirror node.

## Still open (lower priority, don't block on these)

- Bulletin open item #1: HIP-1357's final text hasn't been reviewed by the
  bulletin author. The reward-split heuristic (above) already degrades
  safely if this turns out to differ — it warns rather than guesses when it
  can't separate the two rewards.
- Bulletin open item #2: whether a reward distribution and a fee payout
  could ever land in the same transaction. Already degrades safely —
  `fees_and_rewards_combined` is flagged, never guessed.
- Bulletin open items #3/#10: exact mainnet reward parameters (e.g. the
  HIP-1064 defaults: $25,000/node/year target, ~$68.49/day, 10% minimum
  active-rounds threshold — council-set mainnet values may differ) and
  historical fee-split fractions. Informational/display only; don't affect
  classification.
- Bulletin open item #5: whether regime C (v0.73-v0.77) left queries on
  legacy pricing. Doesn't affect classification either way — only the A→B
  boundary matters to this codebase (see "Fee regimes" above).
- Bulletin open items #7-9 (address book change timing, roster-change
  payout timing, whether 0.0.801 can receive non-reward deposits):
  operator/protocol-mechanics questions that don't affect how this tool
  classifies a credit it actually observes.

## Code map

- `mirror.py` — HTTP GET with retry/backoff, pagination, timestamp helpers,
  and `configure_pool(size)` (sizes the connection pool to match
  `--max-workers` - `requests.Session()` otherwise silently caps concurrency
  at 10 regardless of worker count, found while live-benchmarking: the
  default was raised 5 -> 20 after measuring zero errors up to 75 concurrent
  connections against the public mirror node).
- `nodes.py` — address book (`/api/v1/network/nodes`), reward eligibility
  check, and `node_directory()` (every active node's account/node #/operator
  name, parsed from the mirror node's free-text `description` field - used
  to populate the dashboard's node picker, re-fetched live each run).
- `classify.py` — the classification rule itself (`classify()`), stream and
  category constants.
- `rewards.py` — consensus-node vs. block-node reward split heuristic.
- `boundaries.py` — on-chain cutover resolver (first credit/debit to
  0.0.802/0.0.801).
- `income.py` — date-range aggregation (`income_by_day`, now a
  cache/live-fetch orchestrator — see below) and single-transaction
  lookup (`lookup_transaction`).
- `cache.py` — SQLite-backed local cache of live-fetched data, with
  interval-merge gap-diffing (`missing_ranges`) so nothing is fetched twice.
- `progress.py` — terminal progress bar, measured in seconds of the requested
  range scanned (no pre-flight sampling).
- `html_report.py` — renders the self-contained HTML report; also renders
  the input-form variants used by `webapp.py`.
- `csv_report.py` — additive CSV export of the same daily totals.
- `webapp.py` — local-only (`127.0.0.1`) `http.server` dashboard (`--serve`,
  human-run only - see CLAUDE.md): `/report` and `/transaction` routes reuse
  the same `income.py` pipeline.
- `dashboard.py` — the recommended interactive mode (`--dashboard`): one
  static `dashboard.html` with embedded cached rows, the cache's coverage
  ranges, and an inline JS app (`DASHBOARD_JS`, containing a hand-ported copy
  of `classify.py`'s logic). The app reuses embedded data only for covered
  days. For anything else it fetches payer-side payouts first, then runs the
  parallel node-side scan, directly from the browser. No server, so it's safe
  for an AI agent to run on the user's behalf.
- `cli.py` — argument parsing and wiring; the actual entry point is
  `run.py` at the repo root.

## Data architecture: cache, live fetch

Busy node accounts see thousands of `query_payment_direct` credits per day.
Live-measured in December 2026: 0.0.3 gets ~650/day. Dentons (0.0.18) gets
~14,000/day, nearly all 18-tinybar payments from one bot account
(0.0.10231006). Spike days of 16,000+ credits have been seen on other nodes.
Pre-cutover (legacy fee) days are denser still, at ~5,000-10,000 credits per
node per day. `income_by_day` checks, in order:

1. **Local cache** (`.cache/node_income_v2.sqlite` under the project root,
   gitignored). It holds only the canonical view (paid basis, unsplit, known
   cutover) and only days that ended more than 15 minutes ago.
   `cache.missing_ranges` merges and diffs the recorded coverage against the
   request. (v1 cached whatever the last run's flags produced and could
   record a partial or future day as covered. It is deliberately abandoned,
   not migrated.)
2. **Live fetch** for whatever's still missing (`income._scan_windows`):
   day-aligned windows (1 hour for pre-cutover days) in a thread pool. After
   a window's first page, if the time span those 100 credits covered implies
   more than ~3 more pages, the rest of its span is split into up to 8
   sub-windows that join the pool. The first keeps the exact
   `gt:<last consensus_timestamp>` cursor; the others start on integer
   seconds, so no nanosecond precision is lost at the seams. Page latency
   does not depend on window width (measured), so narrow windows cost nothing
   extra. There is no pre-flight sampling pass any more: it cost ~40% of a
   short run.

Payer-side payouts (dashboard only). After the cutover, account 0.0.801 sees
about 3 transactions a day:
- the daily fee payout, memo "Synthetic node fees payment", which debits
  0.0.802 and credits 0.0.801 its share;
- the daily reward payout, memo "Synthetic node rewards", which debits
  0.0.801;
- a 1-tinybar ping.

Each payout credits every eligible node at once. So an **unfiltered**
`account.id=0.0.801` scan gives every node's payouts for a year in a handful
of pages. Do **not** use `type=debit` on 0.0.801/0.0.802, or scan 0.0.802 at
all: the mirror node handles those pathologically slowly (a year of 0.0.802
debits took 122s; 0.0.801 debits returned a 502). Staking rewards come from
`/api/v1/accounts/<id>/rewards`, which matched the classifier exactly in live
checks. The dashboard shows these first and then runs the full node-side scan.
That scan's numbers replace the payer-side ones per day, and the two are
cross-checked.

Payer-side payout numbers are a preview only. The local cache (`cache.py`)
and the dashboard's in-tab memory of finished days remain the only
data-reuse layers. There is deliberately no pre-built or bundled snapshot.

USD conversions use the mirror node's `/api/v1/network/exchangerate`: the
on-chain rate, with `next_rate` once `current_rate.expiration_time` has
passed. Daily node rewards × that day's rate came to ~$68.49/day for 0.0.3
in late November 2026, consistent with the HIP-1064 default of $25,000/year,
so this is the rate the network itself uses. Shown as an informational
conversion only.
