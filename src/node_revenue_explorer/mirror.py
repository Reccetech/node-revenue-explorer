"""Public Hedera mirror node REST API access: HTTP, pagination, timestamps.

No API key, no signing. Talks only to https://mainnet.mirrornode.hedera.com
(or MIRROR_URL, if a council member points it elsewhere).
"""
import os
import sys
import time
from datetime import datetime, timezone

import requests

MIRROR = os.environ.get("MIRROR_URL", "https://mainnet.mirrornode.hedera.com").rstrip("/")

# requests.Session() defaults to a 10-connection pool (urllib3's pool_maxsize),
# which silently capped concurrency at 10 regardless of --max-workers - found
# while investigating why raising --max-workers past 10 wasn't helping (live
# benchmark: 5 workers 58.9s, 10 workers 30.3s, 20 workers 10.1s, 30 workers
# 6.7s for the same 30-day/30-window fetch, zero retries at any level up to
# 75 workers tested). configure_pool() lets callers size the pool to match
# whatever concurrency they're about to use, instead of guessing a fixed cap.
session = requests.Session()
SLEEP = 0.0


def configure_pool(size):
    adapter = requests.adapters.HTTPAdapter(pool_connections=size, pool_maxsize=size)
    session.mount("https://", adapter)
    session.mount("http://", adapter)


configure_pool(20)  # matches income.py's/cli.py's default --max-workers


def log(msg):
    print(msg, file=sys.stderr)


def api_get(path_or_url, params=None, retries=6):
    """GET with backoff on rate limits, transient server errors, and network failures.

    The public mirror node can hang on deep historical queries (e.g. scanning
    back to the July 2025 reward launch) long enough to hit a read timeout —
    found by actually running this against live mainnet. A raw
    requests.RequestException (timeout, connection reset) must back off and
    retry exactly like a 429/5xx, not crash the whole run.
    """
    url = path_or_url if path_or_url.startswith("http") else MIRROR + path_or_url
    last_exc = None
    for attempt in range(retries):
        try:
            resp = session.get(url, params=params, timeout=30)
        except requests.exceptions.RequestException as exc:
            last_exc = exc
            log(f"  ... network error on attempt {attempt + 1}/{retries} ({exc.__class__.__name__}), retrying")
            time.sleep(min(2**attempt, 30))
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            last_exc = None
            log(f"  ... mirror node returned HTTP {resp.status_code} on attempt {attempt + 1}/{retries}, retrying")
            time.sleep(min(2**attempt, 30))
            continue
        resp.raise_for_status()
        if SLEEP:
            time.sleep(SLEEP)
        return resp.json()
    # Always RuntimeError once retries are exhausted (cli.py turns it into a
    # friendly message) - previously a persistent 429/5xx escaped as a raw
    # HTTPError traceback.
    if last_exc is not None:
        raise RuntimeError(f"giving up on {url} after {retries} attempts") from last_exc
    raise RuntimeError(f"giving up on {url} after {retries} attempts (HTTP {resp.status_code})")


def paginate(path, params, key, on_page=None):
    """Yield items from a paged mirror node list, following links.next.

    Busy node accounts can rack up tens of thousands of query-payment credits
    over a year, meaning thousands of sequential pages. Callers driving a
    progress bar (income.py) pass on_page(1) per page fetched; otherwise this
    logs progress every 20 pages so a long scan doesn't look hung.
    """
    data = api_get(path, params)
    page = 1
    total = 0
    while True:
        items = data.get(key) or []
        total += len(items)
        if on_page is not None:
            on_page(1)
        elif page == 1 or page % 20 == 0:
            log(f"  ... fetched {total} records ({page} pages)")
        yield from items
        nxt = (data.get("links") or {}).get("next")
        if not nxt:
            return
        data = api_get(nxt)
        page += 1


def exchange_rate():
    """Hedera's on-chain HBAR/USD exchange rate, as {"usd_per_hbar", "as_of", "raw"}.

    Same host as everything else - no third-party price API. The network sets
    the HBAR amount of the daily node reward from this rate, so it's the
    natural basis for an informational USD conversion. Returns None (never
    raises) if it can't be fetched: USD figures are optional, HBAR never
    depends on them.
    """
    try:
        raw = api_get("/api/v1/network/exchangerate", retries=2)
    except Exception:  # noqa: BLE001 - optional enrichment, must not break a report
        return None
    rate = usd_per_hbar(raw, time.time())
    if rate is None:
        return None
    return {"usd_per_hbar": rate, "as_of": datetime.now(timezone.utc).isoformat(timespec="minutes"), "raw": raw}


def usd_per_hbar(raw, now_sec):
    """current_rate until its expiration_time, then next_rate."""
    cur = (raw or {}).get("current_rate") or {}
    nxt = (raw or {}).get("next_rate") or {}
    r = nxt if nxt and cur.get("expiration_time") and now_sec >= cur["expiration_time"] else cur
    if not r.get("hbar_equivalent"):
        return None
    return r["cent_equivalent"] / r["hbar_equivalent"] / 100


def exchange_rate_at(timestamp_sec, retries=2):
    """Hedera's on-chain HBAR/USD rate as of a past moment (float USD/HBAR, or None).

    Same endpoint as exchange_rate(), with ?timestamp= so a daily ledger can
    value each day at the rate that applied that day, not at whatever rate
    happens to be current when the report is generated. The ledger passes the
    full retry count: with only 2 tries, a busy run that had the mirror node
    rate-limiting (HTTP 429) left whole days without a price.
    """
    try:
        raw = api_get("/api/v1/network/exchangerate", {"timestamp": f"{timestamp_sec:.9f}"}, retries=retries)
    except Exception:  # noqa: BLE001 - optional enrichment, must not break a report
        return None
    return usd_per_hbar(raw, timestamp_sec)


def balance_at(account_id, timestamp_sec):
    """account_id's balance (tinybars) as of a past moment, or None if unavailable.

    /api/v1/balances snaps to the nearest balance-file timestamp at or before
    the one requested (periodic snapshots, not per-transaction), which is
    exactly what a once-a-day ledger needs and cheap enough to ask for.
    """
    try:
        data = api_get("/api/v1/balances", {"account.id": account_id, "timestamp": f"{timestamp_sec:.9f}"}, retries=2)
    except Exception:  # noqa: BLE001 - optional enrichment, must not break a report
        return None
    rows = data.get("balances") or []
    return rows[0]["balance"] if rows else None


def balance_at_close(account_id, end_sec):
    """account_id's exact balance (tinybars) just before end_sec (an integer
    epoch second, e.g. the next UTC midnight), including every transaction up
    to and including end_sec - 1 second + 999,999,999 nanos.

    /api/v1/balances only snaps to the most recent periodic snapshot (seen
    live: anywhere from seconds to minutes before the requested moment), so
    this adds every transfer between that snapshot and the close. Exact to
    the tinybar - checked live against a full credit+debit scan of a day -
    which is what lets the daily ledger derive a day's incoming HBAR from two
    balances instead of downloading every query payment (millions a year for
    a busy node). Raises RuntimeError if the mirror node can't be reached;
    an account with no balance row yet (not created) counts as 0.
    """
    close = f"{end_sec - 1}.999999999"
    data = api_get("/api/v1/balances", {"account.id": account_id, "timestamp": close})
    rows = data.get("balances") or []
    if not rows:
        return 0
    balance = rows[0]["balance"]
    snapshot = data.get("timestamp")
    if not snapshot:
        return balance
    params = [
        ("account.id", account_id),
        ("timestamp", f"gt:{snapshot}"),
        ("timestamp", f"lte:{close}"),
        ("order", "asc"),
        ("limit", 100),
    ]
    for tx in paginate("/api/v1/transactions", params, "transactions", on_page=lambda _n: None):
        for t in tx.get("transfers") or []:
            if t.get("account") == account_id:
                balance += t["amount"]
    return balance


def ts_key(ts):
    sec, _, nanos = ts.partition(".")
    return int(sec), int(nanos or 0)


def ts_dt(ts):
    return datetime.fromtimestamp(ts_key(ts)[0], tz=timezone.utc)


def date_to_epoch(date_str):
    return int(datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
