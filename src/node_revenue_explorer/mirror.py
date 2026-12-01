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
            time.sleep(min(2**attempt, 30))
            continue
        resp.raise_for_status()
        if SLEEP:
            time.sleep(SLEEP)
        return resp.json()
    if last_exc is not None:
        raise RuntimeError(f"giving up on {url} after {retries} attempts") from last_exc
    resp.raise_for_status()
    raise RuntimeError(f"giving up on {url}")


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


def ts_key(ts):
    sec, _, nanos = ts.partition(".")
    return int(sec), int(nanos or 0)


def ts_dt(ts):
    return datetime.fromtimestamp(ts_key(ts)[0], tz=timezone.utc)


def date_to_epoch(date_str):
    return int(datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
