"""Aggregate classified credits into a date-range report, or classify one transaction."""
import math
import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone

from . import cache as cache_mod
from .classify import CATEGORY, PERIOD_STREAMS, STREAM_LABELS, classify, net_transfers
from .mirror import api_get, date_to_epoch, ts_dt, ts_key
from .nodes import associated_ids, get_node
from .progress import ProgressBar
from .rewards import split_reward

# A UTC day is only cached once it ended this long ago: the mirror node can lag
# consensus, so a day that only just ended may not be fully ingested yet.
SETTLE_SECONDS = 15 * 60
# A window whose first page implies more than this many remaining pages splits
# the rest of its span into sub-windows (see _scan_windows).
SPLIT_THRESHOLD_PAGES = 3
MAX_SPLIT = 8


def report_date(tx_ts, stream, basis, earned_window_h):
    dt = ts_dt(tx_ts)
    if basis == "earned" and stream in PERIOD_STREAMS and dt.hour < earned_window_h:
        return (dt - timedelta(days=1)).date()
    return dt.date()


def _days(start, end):
    cur, stop = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    while cur < stop:
        yield cur
        cur += timedelta(days=1)


def _payout_start(cutover_ts):
    """First full UTC day of the daily-payout regime (regime B), or None."""
    return ts_dt(cutover_ts).date() + timedelta(days=1) if cutover_ts else None


def _window_hours(day_count, max_workers):
    """Enough windows to keep every worker busy (and balanced at the tail),
    without ever letting a window cross a UTC day boundary."""
    for hours in (24, 12, 8, 6, 4, 3, 2, 1):
        if day_count * (24 // hours) >= max_workers * 3:
            return hours
    return 1


def _initial_windows(ranges, cutover_ts, max_workers):
    """Day-aligned (lo_param, lo_sec, hi_sec) windows covering every range.

    Pre-cutover (legacy per-transaction fee) days carry ~5,000-10,000 credits
    each, so they start as 1-hour windows; heavy windows split further at run
    time either way.
    """
    days = [d for s, e in ranges for d in _days(s, e)]
    hours_post = _window_hours(len(days), max_workers)
    payout_start = _payout_start(cutover_ts)
    windows = []
    for day in days:
        hours = 1 if payout_start and day < payout_start else hours_post
        base = date_to_epoch(day.isoformat())
        for h in range(0, 24, hours):
            lo = base + h * 3600
            windows.append((f"gte:{lo}", lo, lo + hours * 3600))
    return windows


def _tx_params(node_account, lo_param, hi_sec, tx_type="credit"):
    return [
        ("account.id", node_account),
        ("type", tx_type),
        ("timestamp", lo_param),
        ("timestamp", f"lt:{hi_sec}"),
        ("order", "asc"),
        ("limit", 100),
    ]


def _scan_windows(node_account, windows, on_tx, max_workers=20, progress=None, tx_type="credit"):
    """Fetch every credit (or, with tx_type="debit", every debit) to node_account
    across `windows`, concurrently.

    The mirror node's cursor (links.next) is sequential within a query, but
    independent time windows aren't, so windows run in a thread pool. Page
    latency doesn't depend on window width (measured live), so narrow windows
    cost nothing extra. A window whose first page shows it's heavy - spike
    days have hit 16,000+ credits for one node - splits its remaining span
    into sub-windows that join the pool, so one busy day never becomes one
    long sequential chain. Splits after the first sub-window sit on integer
    seconds, so no nanosecond precision is lost at the seams; the first keeps
    the exact gt:<last consensus_timestamp> cursor.

    on_tx(tx) is called for every credit, from worker threads, under a lock.
    Returns the number of credit transactions seen.
    """
    lock = threading.Lock()
    seen = [0]
    futures = []
    pool = ThreadPoolExecutor(max_workers=max_workers)

    def submit(window):
        fut = pool.submit(work, window)
        with lock:
            futures.append(fut)

    def work(window):
        lo_param, lo_sec, hi_sec = window
        pos = lo_sec
        data = api_get("/api/v1/transactions", _tx_params(node_account, lo_param, hi_sec, tx_type))
        first_page = True
        while True:
            txs = data.get("transactions") or []
            with lock:
                for tx in txs:
                    seen[0] += 1
                    on_tx(tx)
                if progress is not None:
                    progress.credits += len(txs)
            nxt = (data.get("links") or {}).get("next")
            if txs:
                last_ts = txs[-1]["consensus_timestamp"]
                last_sec = ts_key(last_ts)[0]
                if nxt and first_page:
                    est_pages = (hi_sec - last_sec) / max(last_sec - lo_sec, 1)
                    k = min(math.ceil(est_pages / SPLIT_THRESHOLD_PAGES), MAX_SPLIT)
                    step = (hi_sec - last_sec) // max(k, 1)
                    if k > 1 and step >= 1:
                        for i in range(1, k):
                            sub_lo = last_sec + i * step
                            sub_hi = hi_sec if i == k - 1 else sub_lo + step
                            submit((f"gte:{sub_lo}", sub_lo, sub_hi))
                        hi_sec = last_sec + step
                        nxt = ("/api/v1/transactions", _tx_params(node_account, f"gt:{last_ts}", hi_sec, tx_type))
                reached = min(last_sec, hi_sec)
                if reached > pos:
                    if progress is not None:
                        progress.advance(reached - pos)
                    pos = reached
            first_page = False
            if not nxt:
                break
            data = api_get(*nxt) if isinstance(nxt, tuple) else api_get(nxt)
        if progress is not None and hi_sec > pos:
            progress.advance(hi_sec - pos)

    try:
        for window in windows:
            submit(window)
        # Sub-windows can be added while we wait; keep going until none are new.
        waited = 0
        while True:
            with lock:
                batch = futures[waited:]
            if not batch:
                break
            for fut in batch:
                fut.result()
            waited += len(batch)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # Python 3.9+
    return seen[0]


def _live_fetch_ranges(node_account, ranges, cutover_ts, basis, split_rewards, earned_window_h, has_block_node,
                        max_workers=20, progress=None):
    """Fetch and classify credits to node_account live across disjoint [start, end)
    date ranges. Returns ({(date, stream): [tinybars, count]}, credits_seen),
    restricted to dates inside the requested ranges.

    With --basis earned, a period payout that lands in the first
    earned_window_h hours of a day belongs to the day before - including the
    payout just after each range's end, which is therefore fetched too (and
    the one just after each range's start, which belongs to the day before the
    range, is dropped). Without this an N-day earned report had N-1 payouts.
    """
    windows = _initial_windows(ranges, cutover_ts, max_workers)
    if basis == "earned" and earned_window_h > 0:
        for _, g_end in ranges:
            lo = date_to_epoch(g_end)
            windows.append((f"gte:{lo}", lo, lo + earned_window_h * 3600))
    if progress is not None:
        progress.set_total(sum(hi - lo for _, lo, hi in windows))

    totals = defaultdict(lambda: [0, 0])

    def on_tx(tx):
        for stream, amount in classify(tx, node_account, cutover_ts):
            parts = (
                split_reward(tx, amount, has_block_node)
                if split_rewards and stream == "reward_0.0.801"
                else [(stream, amount)]
            )
            for s, a in parts:
                day = report_date(tx["consensus_timestamp"], s, basis, earned_window_h)
                totals[(day, s)][0] += a
                totals[(day, s)][1] += 1

    seen = _scan_windows(node_account, windows, on_tx, max_workers=max_workers, progress=progress)
    bounds = [(date_cls.fromisoformat(s), date_cls.fromisoformat(e)) for s, e in ranges]
    kept = {key: val for key, val in totals.items() if any(s <= key[0] < e for s, e in bounds)}
    return kept, seen


def last_settled_day_end(now=None):
    """Exclusive end date of the days that are complete and safe to cache."""
    now = now or datetime.now(timezone.utc)
    return (now - timedelta(seconds=SETTLE_SECONDS)).date()


def income_by_day(node_account, start, end, cutover_ts, basis="paid", split_rewards=False, earned_window_h=1,
                   max_workers=20, cache_path=None, show_progress=True, use_cache=True):
    """Return ({(date, stream): [tinybars, transaction_count]}, credit_count) for
    credits to node_account in [start, end).

    The local cache only ever holds the canonical view - paid basis, rewards
    unsplit, the known cutover (callers pass use_cache=False for an override).
    Earlier versions cached whatever the last run's flags produced and served
    it back to runs with different flags; now non-canonical runs always fetch
    live (fast enough since the windowed/parallel rewrite). Only days that
    have settled are ever recorded as covered, so a partial "today" or a
    future date can't be frozen into the cache.
    """
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    # Decided BEFORE fetching: a run that starts before midnight and finishes
    # after it must not cache a day whose last minutes it read too early.
    settled_end = last_settled_day_end()
    # Nothing exists after today; don't spend requests on future days.
    tomorrow = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
    end = min(end, tomorrow)
    if start >= end:
        return {}, 0
    node = get_node(node_account) if split_rewards else None
    has_block_node = bool(node and associated_ids(node))
    use_cache = use_cache and basis == "paid" and not split_rewards

    gaps = cache_mod.missing_ranges(node_account, start, end, cache_path=cache_path) if use_cache else [(start, end)]
    unsettled = {}
    if gaps:
        progress = ProgressBar(enabled=show_progress)
        fetched, _ = _live_fetch_ranges(
            node_account, gaps, cutover_ts, basis, split_rewards, earned_window_h, has_block_node,
            max_workers=max_workers, progress=progress,
        )
        progress.finish()
        if not use_cache:
            return fetched, sum(cnt for _, cnt in fetched.values())

        for g_start, g_end in gaps:
            g_s, g_e = date_cls.fromisoformat(g_start), date_cls.fromisoformat(g_end)
            store_end = min(g_e, settled_end)
            if store_end > g_s:
                subset = {key: val for key, val in fetched.items() if g_s <= key[0] < store_end}
                cache_mod.store(node_account, g_start, store_end.isoformat(), subset, cache_path=cache_path)
            unsettled.update({key: val for key, val in fetched.items() if max(g_s, store_end) <= key[0] < g_e})

    final = cache_mod.load(node_account, start, end, cache_path=cache_path)
    final.update(unsettled)
    seen = sum(cnt for _, cnt in final.values())
    return final, seen


OUTGOING_STREAM = "outgoing"


def _debit_cache_key(node_account):
    """Synthetic cache key so outgoing totals reuse the credit cache's
    records/coverage tables without a schema change - debits are tracked as
    if they were a node named "debit:<account>" with one pseudo-stream."""
    return f"debit:{node_account}"


def _live_fetch_outgoing(node_account, ranges, max_workers=20):
    """Fetch every debit from node_account across disjoint [start, end) date
    ranges. Returns {(date, "outgoing"): [tinybars, count]}, restricted to
    dates inside the requested ranges.

    Node accounts mostly just receive, so this doesn't carry its own
    progress bar - it reuses the same windowed/parallel scan as credits,
    filtered to type=debit instead.
    """
    windows = _initial_windows(ranges, None, max_workers)
    totals = defaultdict(lambda: [0, 0])

    def on_tx(tx):
        debited = -net_transfers(tx).get(node_account, 0)
        if debited > 0:
            day = ts_dt(tx["consensus_timestamp"]).date()
            totals[(day, OUTGOING_STREAM)][0] += debited
            totals[(day, OUTGOING_STREAM)][1] += 1

    _scan_windows(node_account, windows, on_tx, max_workers=max_workers, tx_type="debit")
    bounds = [(date_cls.fromisoformat(s), date_cls.fromisoformat(e)) for s, e in ranges]
    return {key: val for key, val in totals.items() if any(s <= key[0] < e for s, e in bounds)}


def outgoing_by_day(node_account, start, end, max_workers=20, cache_path=None, use_cache=True):
    """Return {date: tinybars} debited from node_account in [start, end).

    Same settled-day caching discipline as income_by_day, keyed under a
    synthetic node name so it doesn't collide with that node's credit rows.
    """
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    settled_end = last_settled_day_end()
    tomorrow = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
    end = min(end, tomorrow)
    if start >= end:
        return {}
    cache_key = _debit_cache_key(node_account)

    gaps = cache_mod.missing_ranges(cache_key, start, end, cache_path=cache_path) if use_cache else [(start, end)]
    unsettled = {}
    if gaps:
        fetched = _live_fetch_outgoing(node_account, gaps, max_workers=max_workers)
        if not use_cache:
            return {day: tb for (day, _), (tb, _) in fetched.items()}
        for g_start, g_end in gaps:
            g_s, g_e = date_cls.fromisoformat(g_start), date_cls.fromisoformat(g_end)
            store_end = min(g_e, settled_end)
            if store_end > g_s:
                subset = {key: val for key, val in fetched.items() if g_s <= key[0] < store_end}
                cache_mod.store(cache_key, g_start, store_end.isoformat(), subset, cache_path=cache_path)
            unsettled.update({key: val for key, val in fetched.items() if max(g_s, store_end) <= key[0] < g_e})

    final = cache_mod.load(cache_key, start, end, cache_path=cache_path)
    final.update(unsettled)
    return {day: tb for (day, _), (tb, _) in final.items()}


def default_date_range(days=365):
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days)
    return start.isoformat(), end.isoformat()


def summarize_by_category(totals):
    """Return {category: tinybars} across the whole report."""
    out = defaultdict(int)
    for (_, stream), (tb, _) in totals.items():
        out[CATEGORY[stream]] += tb
    return out


def incoming_by_day(totals):
    """Return {date: tinybars} - every credit, regardless of stream/category.

    Every credit classify() ever sees lands in some stream (worst case
    "other_credit"), so this is already everything incoming; no separate
    fetch needed beyond what income_by_day already did.
    """
    out = defaultdict(int)
    for (day, _), (tb, _) in totals.items():
        out[day] += tb
    return dict(out)


def normalize_transaction_id(raw):
    """Mirror node wants 0.0.X-seconds-nanos; accept the SDK's 0.0.X@seconds.nanos form too."""
    m = re.match(r"^(\d+\.\d+\.\d+)@(\d+)\.(\d+)$", raw.strip())
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return raw.strip()


def lookup_transaction(transaction_id, cutover_ts):
    """Classify one transaction against every node account it touches.

    Returns (tx, per_node_results, related). `related` is True as soon as the
    classifier produced *any* labeled credit to a node account — including a
    label like other_credit or fees_and_rewards_combined. Those still need to
    be shown, not folded into "not related": a node account can be credited
    by something that isn't node income at all (e.g. an HCS topic custom fee
    that happens to pay a node's account for unrelated reasons), and the
    operator needs to see that distinction, not a blank "nothing found".
    `related` is only False when no known node account was credited by this
    transaction at all.
    """
    tx_id = normalize_transaction_id(transaction_id)
    data = api_get(f"/api/v1/transactions/{tx_id}")
    txs = data.get("transactions") or []
    if not txs:
        return None, [], False
    tx = txs[0]

    results = []
    for account in sorted({t["account"] for t in tx.get("transfers") or []}):
        node = get_node(account)
        if node is None:
            continue
        parts = classify(tx, account, cutover_ts)
        if parts:
            results.append({"node_account": account, "parts": parts})

    return tx, results, bool(results)


def stream_label(stream):
    return STREAM_LABELS.get(stream, stream)
