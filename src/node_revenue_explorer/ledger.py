"""Daily ledger: gross net HBAR + historical HBAR/USD price + account balance,
with no fee/reward/staking classification.

Some council members' accounting guidance doesn't want the fee/reward/
staking breakdown at all - just every day's net HBAR change, valued at that
day's price, with a running balance as a sanity check (modeled directly on
a real council member's monthly report). This is the CLI's and the HTML
report's primary output; the dashboard additionally offers the classified
breakdown income.py already produces, since the two aren't mutually
exclusive there.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date as date_cls
from datetime import timedelta

from . import cache as cache_mod
from . import mirror
from .income import incoming_by_day, last_settled_day_end, outgoing_by_day

TINYBARS_PER_HBAR = 100_000_000


def _days(start, end):
    cur, stop = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    while cur < stop:
        yield cur
        cur += timedelta(days=1)


def _day_close_epoch(day):
    """Last instant of a UTC day, as a float epoch second - the "closing"
    moment for that day's rate/balance, matching a daily-close convention."""
    return mirror.date_to_epoch((day + timedelta(days=1)).isoformat()) - 1


def _fetch_daily(days, cache_path, loader, fetch_one, storer):
    """Shared fill-the-gaps pattern for per-day rate/balance lookups:
    load whatever's already cached for settled days, fetch the rest
    (concurrently - a year is 365 lookups), and cache the settled ones."""
    settled_end = last_settled_day_end()
    settled_days = [d for d in days if d < settled_end]
    values = dict(loader(settled_days)) if settled_days else {}
    missing = [d for d in days if d not in values]
    if not missing:
        return values
    with ThreadPoolExecutor(max_workers=20) as pool:
        fetched = dict(zip(missing, pool.map(fetch_one, missing)))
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


def _fetch_daily_rates(days, cache_path):
    return _fetch_daily(
        days, cache_path,
        loader=lambda ds: cache_mod.load_daily_rates(ds, cache_path=cache_path),
        fetch_one=lambda d: mirror.exchange_rate_at(_day_close_epoch(d)),
        storer=lambda fresh: cache_mod.store_daily_rates(fresh, cache_path=cache_path),
    )


def _fetch_daily_balances(node_account, days, cache_path):
    return _fetch_daily(
        days, cache_path,
        loader=lambda ds: cache_mod.load_daily_balances(node_account, ds, cache_path=cache_path),
        fetch_one=lambda d: mirror.balance_at(node_account, _day_close_epoch(d)),
        storer=lambda fresh: cache_mod.store_daily_balances(node_account, fresh, cache_path=cache_path),
    )


def build_ledger(node_account, start, end, totals, max_workers=20, cache_path=None, use_cache=True):
    """Return (rows, total_row) for [start, end).

    rows is one dict per day, oldest first: date, incoming_tb, outgoing_tb,
    net_tb, usd_per_hbar (or None if the rate couldn't be fetched that day),
    income_usd (or None), balance_tb (or None). total_row sums the same
    fields (income_usd is None if any day's rate was unavailable, same as
    Arlan's spreadsheet only being able to total a column with no gaps).
    """
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    incoming = incoming_by_day(totals)
    outgoing = outgoing_by_day(
        node_account, start, end, max_workers=max_workers, cache_path=cache_path, use_cache=use_cache,
    )
    days = list(_days(start, end))
    rates = _fetch_daily_rates(days, cache_path)
    balances = _fetch_daily_balances(node_account, days, cache_path)

    rows = []
    for day in days:
        inc = incoming.get(day, 0)
        out = outgoing.get(day, 0)
        net = inc - out
        rate = rates.get(day)
        rows.append({
            "date": day,
            "incoming_tb": inc,
            "outgoing_tb": out,
            "net_tb": net,
            "usd_per_hbar": rate,
            "income_usd": (net / TINYBARS_PER_HBAR * rate) if rate is not None else None,
            "balance_tb": balances.get(day),
        })

    all_rated = rows and all(r["income_usd"] is not None for r in rows)
    total = {
        "incoming_tb": sum(r["incoming_tb"] for r in rows),
        "outgoing_tb": sum(r["outgoing_tb"] for r in rows),
        "net_tb": sum(r["net_tb"] for r in rows),
        "income_usd": sum(r["income_usd"] for r in rows) if all_rated else None,
    }
    return rows, total
