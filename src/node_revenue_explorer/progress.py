"""Pre-flight sampling and a terminal progress bar for live mirror node fetches.

The mirror node API exposes no total-count endpoint, so before committing to
a full live fetch we fully page through one sample day to measure pages/day
and seconds/page, then extrapolate a total for the requested gap. See PRD
section 5.8.
"""
import sys
import threading
import time
from datetime import date as date_cls
from datetime import timedelta

from .mirror import date_to_epoch, log, paginate


def sample_pages_per_day(node_account, start):
    """Fully page through one day near `start`; return (pages_for_that_day, seconds_per_page)."""
    day = date_cls.fromisoformat(start)
    params = [
        ("account.id", node_account),
        ("type", "credit"),
        ("timestamp", f"gte:{date_to_epoch(day.isoformat())}"),
        ("timestamp", f"lt:{date_to_epoch((day + timedelta(days=1)).isoformat())}"),
        ("order", "asc"),
        ("limit", 100),
    ]
    pages = [0]
    t0 = time.monotonic()
    for _ in paginate("/api/v1/transactions", params, "transactions", on_page=lambda n: pages.__setitem__(0, pages[0] + n)):
        pass
    elapsed = time.monotonic() - t0
    pages_for_day = max(pages[0], 1)
    return pages_for_day, elapsed / pages_for_day


def estimate(node_account, ranges):
    """Return (estimated_total_pages, estimated_seconds) across all (start, end) ranges."""
    if not ranges:
        return 0, 0.0
    pages_per_day, seconds_per_page = sample_pages_per_day(node_account, ranges[0][0])
    total_days = sum((date_cls.fromisoformat(e) - date_cls.fromisoformat(s)).days for s, e in ranges)
    total_pages = max(total_days * pages_per_day, 1)
    return total_pages, total_pages * seconds_per_page


class ProgressBar:
    """Updated from multiple fetch threads as windows complete; guarded by a lock."""

    def __init__(self, total_pages, estimated_seconds, enabled=True):
        self.total_pages = max(total_pages, 1)
        self.done_pages = 0
        self.estimated_seconds = estimated_seconds
        self.enabled = enabled
        self.start_time = time.monotonic()
        self._lock = threading.Lock()
        if enabled:
            log(f"Estimated {self.total_pages} pages, ~{_fmt_duration(estimated_seconds)}")

    def advance(self, pages):
        with self._lock:
            self.done_pages += pages
            if not self.enabled:
                return
            frac = min(self.done_pages / self.total_pages, 1.0)
            filled = int(frac * 20)
            bar = "#" * filled + "-" * (20 - filled)
            elapsed = time.monotonic() - self.start_time
            remaining = max(self.estimated_seconds - elapsed, 0) if frac < 1 else 0
            print(
                f"\r  [{bar}] {frac * 100:4.1f}% ({self.done_pages}/{self.total_pages} pages) "
                f"~{_fmt_duration(remaining)} remaining",
                end="", file=sys.stderr, flush=True,
            )
            if frac >= 1.0:
                print(file=sys.stderr)


def _fmt_duration(seconds):
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"
