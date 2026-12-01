"""Write the same daily totals shown in the HTML report to CSV."""
import csv

from .classify import CATEGORY, TINYBARS_PER_HBAR


def write_csv(totals, path):
    rows = [
        (day.isoformat(), stream, CATEGORY[stream], tb, f"{tb / TINYBARS_PER_HBAR:.8f}", count)
        for (day, stream), (tb, count) in sorted(totals.items())
    ]
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date_utc", "stream", "category", "tinybars", "hbar", "transactions"])
        w.writerows(rows)
