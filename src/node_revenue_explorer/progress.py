"""Terminal progress bar for live mirror node fetches.

The mirror node exposes no total-count endpoint. Earlier versions paged
through one whole sample day sequentially before every fetch just to
estimate a page count - measured at ~40% of a short run's wall time (and far
more on a dense pre-cutover or spike day), with the sample's data thrown
away. Instead, progress is measured in seconds of the requested time range
already scanned: each window reports how far its (ascending) cursor has
reached, which is known exactly and costs nothing extra. No ETA is shown:
credits are wildly uneven across a range (one bot can add ~14,000 a day to
a single node), so a time-based extrapolation was badly misleading.
"""
import sys
import threading
import time

from .mirror import log


class ProgressBar:
    """Updated from multiple fetch threads; guarded by a lock."""

    def __init__(self, total=0, enabled=True):
        self.total = max(total, 1)
        self.done = 0
        self.credits = 0
        self.enabled = enabled
        self.start_time = time.monotonic()
        self._last_draw = 0.0
        self._lock = threading.Lock()

    def set_total(self, total):
        with self._lock:
            self.total = max(total, 1)

    def advance(self, amount):
        with self._lock:
            self.done += amount
            if not self.enabled:
                return
            now = time.monotonic()
            if now - self._last_draw < 0.2 and self.done < self.total:
                return
            self._last_draw = now
            self._draw(now)

    def _draw(self, now):
        frac = min(self.done / self.total, 1.0)
        filled = int(frac * 20)
        bar = "#" * filled + "-" * (20 - filled)
        elapsed = now - self.start_time
        print(f"\r  [{bar}] {frac * 100:5.1f}% of range scanned, {self.credits:,} credits, "
              f"{_fmt_duration(elapsed)} elapsed   ", end="", file=sys.stderr, flush=True)

    def finish(self):
        with self._lock:
            if self.enabled and self._last_draw:
                self._draw(time.monotonic())
                print(file=sys.stderr)
                log(f"  ... fetched in {_fmt_duration(time.monotonic() - self.start_time)}")


def _fmt_duration(seconds):
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"
