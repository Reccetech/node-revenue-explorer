"""Write the same daily ledger shown in the HTML report to CSV.

Column order follows a real council member's own monthly report (Date, Net
HBAR, Cost Basis, Daily Income, Incoming, Outgoing, Balance) - this is meant
to be the thing that replaces building that report by hand every month.
"""
import csv

from .ledger import TINYBARS_PER_HBAR


def _hbar(tb):
    return f"{tb / TINYBARS_PER_HBAR:.8f}"


def write_csv(rows, total, path):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "date_utc", "net_hbar", "hbar_price_usd", "daily_income_usd",
            "incoming_hbar", "outgoing_hbar", "balance_hbar",
        ])
        for r in rows:
            w.writerow([
                r["date"].isoformat(),
                _hbar(r["net_tb"]),
                f'{r["usd_per_hbar"]:.5f}' if r["usd_per_hbar"] is not None else "",
                f'{r["income_usd"]:.2f}' if r["income_usd"] is not None else "",
                _hbar(r["incoming_tb"]),
                _hbar(r["outgoing_tb"]),
                _hbar(r["balance_tb"]) if r["balance_tb"] is not None else "",
            ])
        w.writerow([
            "Total",
            _hbar(total["net_tb"]),
            "",
            f'{total["income_usd"]:.2f}' if total["income_usd"] is not None else "",
            _hbar(total["incoming_tb"]),
            _hbar(total["outgoing_tb"]),
            "",
        ])
