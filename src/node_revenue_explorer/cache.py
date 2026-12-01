"""Local incremental cache of live-fetched daily aggregates (PRD section 5.8).

Not committed to git (see .gitignore). Whenever a live fetch covers date
range [start, end) for a node, both the aggregated rows and the covered
range itself are recorded here, so a later request - even for an
overlapping but not identical range - can skip the network entirely for
anything already covered. This is the only data-reuse layer in the tool;
there is no pre-built/bundled snapshot - every node's data is populated the
first time someone actually asks for it, via a live fetch sped up by
mirror.py's concurrency (see PRD section 5.8/9).
"""
import sqlite3
from contextlib import closing
from datetime import date as date_cls
from pathlib import Path

DEFAULT_CACHE_PATH = Path(".cache") / "node_income.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    node TEXT NOT NULL,
    date TEXT NOT NULL,
    stream TEXT NOT NULL,
    tinybars INTEGER NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (node, date, stream)
);
CREATE TABLE IF NOT EXISTS coverage (
    node TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL
);
"""


def _connect(cache_path):
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cache_path)
    conn.executescript(_SCHEMA)
    return conn


def _merge_ranges(ranges):
    """Merge overlapping/adjacent (date, date) ranges into a minimal sorted list."""
    if not ranges:
        return []
    ranges = sorted(ranges)
    merged = [ranges[0]]
    for start, end in ranges[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def covered_ranges(node_account, cache_path=DEFAULT_CACHE_PATH):
    """Return merged [start, end) date ranges already cached for this node."""
    with closing(_connect(cache_path)) as conn:
        rows = conn.execute(
            "SELECT start, end FROM coverage WHERE node = ? ORDER BY start", (node_account,)
        ).fetchall()
    return _merge_ranges([(date_cls.fromisoformat(s), date_cls.fromisoformat(e)) for s, e in rows])


def missing_ranges(node_account, start, end, cache_path=DEFAULT_CACHE_PATH):
    """Return the [start, end) date-string sub-ranges not yet covered by the local cache."""
    want_start = date_cls.fromisoformat(start)
    want_end = date_cls.fromisoformat(end)
    covered = covered_ranges(node_account, cache_path)

    gaps = []
    cursor = want_start
    for cov_start, cov_end in covered:
        if cov_end <= cursor or cov_start >= want_end:
            continue
        if cov_start > cursor:
            gaps.append((cursor, min(cov_start, want_end)))
        cursor = max(cursor, cov_end)
        if cursor >= want_end:
            break
    if cursor < want_end:
        gaps.append((cursor, want_end))
    return [(s.isoformat(), e.isoformat()) for s, e in gaps if s < e]


def load_all(cache_path=DEFAULT_CACHE_PATH):
    """Return {(node, date, stream): [tinybars, count]} for every cached record, any node."""
    with closing(_connect(cache_path)) as conn:
        rows = conn.execute("SELECT node, date, stream, tinybars, count FROM records").fetchall()
    return {(node, date_cls.fromisoformat(d), stream): [tb, cnt] for node, d, stream, tb, cnt in rows}


def load(node_account, start, end, cache_path=DEFAULT_CACHE_PATH):
    """Return {(date, stream): [tinybars, count]} for cached rows in [start, end)."""
    with closing(_connect(cache_path)) as conn:
        rows = conn.execute(
            "SELECT date, stream, tinybars, count FROM records WHERE node = ? AND date >= ? AND date < ?",
            (node_account, start, end),
        ).fetchall()
    return {(date_cls.fromisoformat(d), stream): [tb, cnt] for d, stream, tb, cnt in rows}


def store(node_account, start, end, totals, cache_path=DEFAULT_CACHE_PATH):
    """Persist freshly fetched totals for [start, end) and record the range as covered."""
    with closing(_connect(cache_path)) as conn:
        for (day, stream), (tinybars, count) in totals.items():
            conn.execute(
                "INSERT OR REPLACE INTO records (node, date, stream, tinybars, count) VALUES (?, ?, ?, ?, ?)",
                (node_account, day.isoformat(), stream, tinybars, count),
            )
        conn.execute("INSERT INTO coverage (node, start, end) VALUES (?, ?, ?)", (node_account, start, end))
        conn.commit()
