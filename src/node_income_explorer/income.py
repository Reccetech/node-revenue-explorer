"""Aggregate classified credits into a date-range report, or classify one transaction."""
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone

from . import cache as cache_mod
from .classify import CATEGORY, PERIOD_STREAMS, STREAM_LABELS, classify
from .mirror import api_get, date_to_epoch, paginate, ts_dt
from .nodes import associated_ids, get_node
from .progress import ProgressBar, estimate as estimate_fetch
from .rewards import split_reward


def report_date(tx_ts, stream, basis, earned_window_h):
    dt = ts_dt(tx_ts)
    if basis == "earned" and stream in PERIOD_STREAMS and dt.hour < earned_window_h:
        return (dt - timedelta(days=1)).date()
    return dt.date()


def _date_windows(start, end, window_days):
    """Split [start, end) into window_days-sized (start, end) date-string chunks."""
    cur = date_cls.fromisoformat(start)
    stop = date_cls.fromisoformat(end)
    windows = []
    while cur < stop:
        nxt = min(cur + timedelta(days=window_days), stop)
        windows.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return windows


def _fetch_window(node_account, start, end, cutover_ts, basis, split_rewards, earned_window_h, has_block_node,
                   progress=None):
    params = [
        ("account.id", node_account),
        ("type", "credit"),
        ("timestamp", f"gte:{date_to_epoch(start)}"),
        ("timestamp", f"lt:{date_to_epoch(end)}"),
        ("order", "asc"),
        ("limit", 100),
    ]
    totals = defaultdict(lambda: [0, 0])
    seen = 0
    on_page = progress.advance if progress is not None else None
    for tx in paginate("/api/v1/transactions", params, "transactions", on_page=on_page):
        seen += 1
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
    return totals, seen


def _live_fetch_ranges(node_account, ranges, cutover_ts, basis, split_rewards, earned_window_h, has_block_node,
                        window_days=14, max_workers=20, progress=None):
    """Fetch credits to node_account live from the mirror node across one or more
    disjoint [start, end) date ranges.

    A busy node account can rack up tens of thousands of query-payment credits
    over a year (found via live testing: node 0.0.3 alone sees ~400-600/day),
    each requiring a separate paginated mirror node call. The mirror node's
    cursor-based pagination (links.next) is inherently sequential within a
    query, but independent date windows have no such dependency, so every
    window across every range is fetched concurrently in one pool to cut
    real wall time (bounded by the public mirror node's own throughput/rate
    limits, not by us).
    """
    all_windows = [w for g_start, g_end in ranges for w in _date_windows(g_start, g_end, window_days)]
    if len(all_windows) == 1:
        w_start, w_end = all_windows[0]
        return _fetch_window(
            node_account, w_start, w_end, cutover_ts, basis, split_rewards, earned_window_h, has_block_node, progress,
        )

    totals = defaultdict(lambda: [0, 0])
    seen = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [
            pool.submit(
                _fetch_window, node_account, w_start, w_end, cutover_ts, basis, split_rewards,
                earned_window_h, has_block_node, progress,
            )
            for w_start, w_end in all_windows
        ]
        for future in as_completed(futures):
            window_totals, window_seen = future.result()
            seen += window_seen
            for key, (tb, cnt) in window_totals.items():
                totals[key][0] += tb
                totals[key][1] += cnt
    return totals, seen


def income_by_day(node_account, start, end, cutover_ts, basis="paid", split_rewards=False, earned_window_h=1,
                   window_days=14, max_workers=20, cache_path=None, show_progress=True):
    """Return {(date, stream): [tinybars, transaction_count]} for credits to node_account in [start, end).

    Checks the local cache first; only the dates it doesn't already cover are
    ever fetched from the mirror node, and whatever is fetched gets stored
    back into the cache so the same request never pays twice. `seen` in the
    return value is the number of classified (date, stream) credits across
    the result, not a raw transaction count - a fully-cached request makes no
    live calls at all, so there's no raw transaction count to report.
    """
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    node = get_node(node_account) if split_rewards else None
    has_block_node = bool(node and associated_ids(node))

    gaps = cache_mod.missing_ranges(node_account, start, end, cache_path=cache_path)

    if gaps:
        progress = None
        if show_progress:
            total_pages, est_seconds = estimate_fetch(node_account, gaps)
            progress = ProgressBar(total_pages, est_seconds)
        fetched, _ = _live_fetch_ranges(
            node_account, gaps, cutover_ts, basis, split_rewards, earned_window_h, has_block_node,
            window_days=window_days, max_workers=max_workers, progress=progress,
        )

        for g_start, g_end in gaps:
            g_s, g_e = date_cls.fromisoformat(g_start), date_cls.fromisoformat(g_end)
            subset = {key: val for key, val in fetched.items() if g_s <= key[0] < g_e}
            cache_mod.store(node_account, g_start, g_end, subset, cache_path=cache_path)

    final = cache_mod.load(node_account, start, end, cache_path=cache_path)
    seen = sum(cnt for _, cnt in final.values())
    return final, seen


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
