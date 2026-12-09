"""Daily ledger: gross net HBAR + historical HBAR/USD price + account balance,
with no fee/reward/staking classification.

Some council members' accounting guidance doesn't want the fee/reward/
staking breakdown at all - just every day's net HBAR change, valued at that
day's price, with a running balance as a sanity check (modeled directly on
a real council member's monthly report). This is the CLI's and the HTML
report's primary output; the dashboard additionally offers the classified
breakdown income.py already produces, since the two aren't mutually
exclusive there.

How a day's numbers are derived (no per-credit scan):
  net      = balance at this day's close - balance at the previous day's close
  outgoing = every debit that day (income.outgoing_by_day - node accounts
             rarely send, so this scan is small)
  incoming = net + outgoing
Busy nodes can receive thousands of tiny credits a day (0.0.4: ~11,000/day
before the 2026-02-19 switch to daily fee payouts, when every transaction
paid its node directly). Downloading every one just to add them up flooded
the public mirror node with requests until it rate-limited (HTTP 429) - a
real council member's year-long run spent most of its time in retries.
Two exact balances per day give the same total (verified live to the
tinybar against a full credit+debit scan), for ~2 requests per day.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date as date_cls
from datetime import timedelta

from . import cache as cache_mod
from . import mirror
from .income import last_settled_day_end, outgoing_by_day

TINYBARS_PER_HBAR = 100_000_000
# Second pass for any day whose lookup still failed after its own retries:
# fewer workers, so a mirror node that was rate-limiting the first pass gets
# some breathing room.
RETRY_PASS_WORKERS = 4


class LedgerDataUnavailable(RuntimeError):
    """A day's balance couldn't be fetched even after retrying. Subclasses
    RuntimeError so cli.main()'s friendly "couldn't reach the mirror node"
    handling covers it - whatever was fetched is already cached, so simply
    re-running picks up where this left off."""


def _days(start, end):
    cur, stop = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    while cur < stop:
        yield cur
        cur += timedelta(days=1)


def _day_end_epoch(day):
    """Integer epoch second of the midnight that ends a UTC day."""
    return mirror.date_to_epoch((day + timedelta(days=1)).isoformat())


def _day_close_epoch(day):
    """Last whole second of a UTC day, as a float epoch second - the "closing"
    moment for that day's rate, matching a daily-close convention."""
    return _day_end_epoch(day) - 1


def _try(fetch_one, day):
    try:
        return fetch_one(day)
    except RuntimeError:  # retries exhausted - leave it for the retry pass
        return None


def _fetch_daily(days, cache_path, loader, fetch_one, storer, max_workers=20):
    """Shared fill-the-gaps pattern for per-day rate/balance lookups:
    load whatever's already cached for settled days, fetch the rest
    (concurrently - a year is 365 lookups), retry any that failed in a
    second, gentler pass, and cache the settled ones. A day that still
    failed is simply absent from the result - the caller decides whether
    that's a gap to flag or a hard error."""
    settled_end = last_settled_day_end()
    settled_days = [d for d in days if d < settled_end]
    values = dict(loader(settled_days)) if settled_days else {}
    missing = [d for d in days if d not in values]
    if not missing:
        return values
    fetched = {}
    for workers in (max_workers, RETRY_PASS_WORKERS):
        todo = [d for d in missing if fetched.get(d) is None]
        if not todo:
            break
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo)))) as pool:
            fetched.update(zip(todo, pool.map(lambda d: _try(fetch_one, d), todo)))
    fresh = {}
    for day, value in fetched.items():
        if value is None:
            continue
        values[day] = value
        if day < settled_end:
            fresh[day] = value
    if fresh:
        storer(fresh)
    return values


def _fetch_daily_rates(days, cache_path, max_workers=20):
    return _fetch_daily(
        days, cache_path,
        loader=lambda ds: cache_mod.load_daily_rates(ds, cache_path=cache_path),
        fetch_one=lambda d: mirror.exchange_rate_at(_day_close_epoch(d), retries=6),
        storer=lambda fresh: cache_mod.store_daily_rates(fresh, cache_path=cache_path),
        max_workers=max_workers,
    )


def _fetch_daily_balances(node_account, days, cache_path, max_workers=20):
    return _fetch_daily(
        days, cache_path,
        loader=lambda ds: cache_mod.load_daily_balances(node_account, ds, cache_path=cache_path),
        fetch_one=lambda d: mirror.balance_at_close(node_account, _day_end_epoch(d)),
        storer=lambda fresh: cache_mod.store_daily_balances(node_account, fresh, cache_path=cache_path),
        max_workers=max_workers,
    )


def build_ledger(node_account, start, end, max_workers=20, cache_path=None, use_cache=True):
    """Return (rows, total) for [start, end).

    rows is one dict per day, oldest first: date, incoming_tb, outgoing_tb,
    net_tb, usd_per_hbar (or None if the rate couldn't be fetched that day),
    income_usd (or None), balance_tb. total sums the same fields (income_usd
    is None if any day's rate was unavailable, same as Arlan's spreadsheet
    only being able to total a column with no gaps) and lists any unpriced
    days under "unpriced_days" so the report can say so.

    Raises LedgerDataUnavailable if any needed day-close balance couldn't be
    fetched: incoming/net can't be derived without it, and a silently blank
    or wrong row is worse than a clear "try again".
    """
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    days = list(_days(start, end))
    if not days:
        return [], {"incoming_tb": 0, "outgoing_tb": 0, "net_tb": 0, "income_usd": None, "unpriced_days": []}
    outgoing = outgoing_by_day(
        node_account, start, end, max_workers=max_workers, cache_path=cache_path, use_cache=use_cache,
    )
    # One extra day: the close before `start` is the opening balance.
    balance_days = [days[0] - timedelta(days=1)] + days
    mirror.log(f"Fetching {len(balance_days)} day-close balances and {len(days)} daily HBAR/USD prices...")
    balances = _fetch_daily_balances(node_account, balance_days, cache_path, max_workers=max_workers)
    unavailable = [d for d in balance_days if d not in balances]
    if unavailable:
        shown = ", ".join(d.isoformat() for d in unavailable[:5]) + (" ..." if len(unavailable) > 5 else "")
        raise LedgerDataUnavailable(
            f"the mirror node didn't return the account balance for {len(unavailable)} day(s) "
            f"({shown}) even after retrying. Everything else fetched so far is saved; "
            "run the same command again to fill in the rest."
        )
    rates = _fetch_daily_rates(days, cache_path, max_workers=max_workers)

    rows = []
    for prev, day in zip(balance_days, days):
        out = outgoing.get(day, 0)
        net = balances[day] - balances[prev]
        rate = rates.get(day)
        rows.append({
            "date": day,
            "incoming_tb": net + out,
            "outgoing_tb": out,
            "net_tb": net,
            "usd_per_hbar": rate,
            "income_usd": (net / TINYBARS_PER_HBAR * rate) if rate is not None else None,
            "balance_tb": balances[day],
        })

    unpriced = [r["date"] for r in rows if r["usd_per_hbar"] is None]
    total = {
        "incoming_tb": sum(r["incoming_tb"] for r in rows),
        "outgoing_tb": sum(r["outgoing_tb"] for r in rows),
        "net_tb": sum(r["net_tb"] for r in rows),
        "income_usd": None if unpriced else sum(r["income_usd"] for r in rows),
        "unpriced_days": unpriced,
    }
    return rows, total


def ledger_warnings(total):
    """Plain-language warnings for a finished ledger - currently just days
    left without a price, so a blank cell is never silent."""
    unpriced = total.get("unpriced_days") or []
    if not unpriced:
        return []
    shown = ", ".join(d.isoformat() for d in unpriced[:10]) + (" ..." if len(unpriced) > 10 else "")
    return [
        f"The mirror node didn't return an HBAR/USD price for {len(unpriced)} day(s) ({shown}), so "
        "those days' Daily Income and the USD total are blank. Run the same report again to fill them in "
        "- prices already fetched are saved and won't be downloaded again."
    ]
