"""Independent "answer key" for the daily ledger, computed straight from the
public mirror node WITHOUT importing any of the tool's own code.

The point of a check is that it can disagree with the thing it checks, so
nothing here reuses node_revenue_explorer (not its HTTP client, pagination,
date helpers, rate parsing or balance logic). Where the tool takes a shortcut,
this takes the long way round:

- Incoming/outgoing: the tool derives incoming from day-close balances and
  scans only debits. Here every transaction touching the account that day
  is downloaded (credits and debits, no type filter) and each one's net
  effect on the account is summed: positive -> incoming, negative -> outgoing.
- Day-close balance: the tool starts from the last balance snapshot BEFORE
  midnight and adds the transfers after it. Here we start from a snapshot
  AFTER midnight and subtract the transfers between midnight and it - a
  different snapshot, walked in the opposite direction.
- HBAR/USD price: re-parsed from the raw exchange-rate response with its
  own (re-written) current/next-rate selection.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

MIRROR = "https://mainnet-public.mirrornode.hedera.com"
_local = threading.local()


def _session():
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session


def get(path_or_url, params=None, attempts=8):
    url = path_or_url if path_or_url.startswith("http") else MIRROR + path_or_url
    for attempt in range(attempts):
        try:
            resp = _session().get(url, params=params, timeout=60)
        except requests.RequestException:
            time.sleep(min(2 ** attempt, 30))
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(2 ** attempt, 30))
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"reference: gave up on {url}")


def pages(path, params, key):
    data = get(path, params)
    while True:
        yield from data.get(key) or []
        nxt = (data.get("links") or {}).get("next")
        if not nxt:
            return
        data = get(nxt)


def midnight(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def node_accounts():
    return sorted(
        {n["node_account_id"] for n in pages("/api/v1/network/nodes", {"limit": 25}, "nodes")},
        key=lambda a: int(a.split(".")[-1]),
    )


def _net_for(tx, account):
    return sum(t["amount"] for t in tx.get("transfers") or [] if t["account"] == account)


def _scan_hour(account, lo, hi):
    """(incoming, outgoing, tx_count) for transactions in [lo, hi)."""
    inc = out = n = 0
    params = [("account.id", account), ("timestamp", f"gte:{lo}"), ("timestamp", f"lt:{hi}"),
              ("order", "asc"), ("limit", 100)]
    for tx in pages("/api/v1/transactions", params, "transactions"):
        n += 1
        net = _net_for(tx, account)
        if net > 0:
            inc += net
        elif net < 0:
            out -= net
    return inc, out, n


def daily_flows(account, days, workers=16):
    """{day: {"incoming": tb, "outgoing": tb, "transactions": n}} from a full scan,
    one hour-window per task so busy nodes still finish in reasonable time."""
    tasks = [(day, midnight(day) + h * 3600) for day in days for h in range(24)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda t: _scan_hour(account, t[1], t[1] + 3600), tasks))
    flows = {day: {"incoming": 0, "outgoing": 0, "transactions": 0} for day in days}
    for (day, _), (inc, out, n) in zip(tasks, results):
        flows[day]["incoming"] += inc
        flows[day]["outgoing"] += out
        flows[day]["transactions"] += n
    return flows


def close_balance(account, day):
    """Balance at the very end of `day` (UTC), via the first snapshot AFTER
    midnight minus everything that happened between midnight and it."""
    end = midnight(day + timedelta(days=1))
    probe = end + 1800  # snapshots are frequent; one within 30 min of midnight is typical
    data = get("/api/v1/balances", {"account.id": account, "timestamp": f"lte:{probe}"})
    rows = data.get("balances") or []
    if not rows:
        return 0
    balance, snap = rows[0]["balance"], data["timestamp"]
    snap_sec = int(snap.split(".")[0])
    if snap_sec >= end:  # snapshot after midnight: undo [midnight, snapshot]
        params = [("account.id", account), ("timestamp", f"gte:{end}"), ("timestamp", f"lte:{snap}"),
                  ("limit", 100), ("order", "asc")]
        sign = -1
    else:  # no snapshot since midnight yet: roll forward (snapshot, midnight)
        params = [("account.id", account), ("timestamp", f"gt:{snap}"), ("timestamp", f"lt:{end}"),
                  ("limit", 100), ("order", "asc")]
        sign = 1
    for tx in pages("/api/v1/transactions", params, "transactions"):
        balance += sign * _net_for(tx, account)
    return balance


def usd_per_hbar_at(ts_sec):
    """Hedera's on-chain HBAR/USD at ts_sec: the rate whose validity window
    contains ts (current until it expires, then next)."""
    raw = get("/api/v1/network/exchangerate", {"timestamp": f"{ts_sec}"})
    cur, nxt = raw["current_rate"], raw["next_rate"]
    rate = nxt if ts_sec >= cur["expiration_time"] else cur
    return rate["cent_equivalent"] / rate["hbar_equivalent"] / 100


def day_close_price(day):
    return usd_per_hbar_at(midnight(day + timedelta(days=1)) - 1)


def days_between(start, end):
    d = date.fromisoformat(start)
    stop = date.fromisoformat(end)
    while d < stop:
        yield d
        d += timedelta(days=1)
