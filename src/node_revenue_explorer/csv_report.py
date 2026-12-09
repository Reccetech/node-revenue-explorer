"""The daily ledger shown in the HTML report, as spreadsheet-ready rows.

Column order follows a real council member's own monthly report (Date, Net
HBAR, Cost Basis, Daily Income, Incoming, Outgoing, Balance) - this is meant
to be the thing that replaces building that report by hand every month.

Every cell is a bare number: units live in the column headers, never in the
cells ("1047.72244201", not "1,047.72244201 HBAR" or "$67.98"), with no
thousands separators, so pasting or importing into a spreadsheet gives real
numbers rather than text. The same rows back three outputs: the CLI's
--csv file, and the HTML report's "Download CSV" and "Copy table" buttons.
"""
import csv
import io

from .ledger import TINYBARS_PER_HBAR

HEADERS = [
    "Date (UTC)", "Net (HBAR)", "HBAR Price (USD)", "Daily Income (USD)",
    "Incoming (HBAR)", "Outgoing (HBAR)", "Balance (HBAR)",
]


def _hbar(tb):
    return f"{tb / TINYBARS_PER_HBAR:.8f}"


def _price(rate):
    return f"{rate:.5f}" if rate is not None else ""


def _usd(value):
    return f"{value:.2f}" if value is not None else ""


def ledger_table(rows, total):
    """Header row, one row per day, then a Total row - all plain strings."""
    table = [list(HEADERS)]
    for r in rows:
        table.append([
            r["date"].isoformat(),
            _hbar(r["net_tb"]),
            _price(r["usd_per_hbar"]),
            _usd(r["income_usd"]),
            _hbar(r["incoming_tb"]),
            _hbar(r["outgoing_tb"]),
            _hbar(r["balance_tb"]) if r["balance_tb"] is not None else "",
        ])
    table.append([
        "Total",
        _hbar(total["net_tb"]),
        "",
        _usd(total["income_usd"]),
        _hbar(total["incoming_tb"]),
        _hbar(total["outgoing_tb"]),
        "",
    ])
    return table


def ledger_csv_text(rows, total):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(ledger_table(rows, total))
    return buf.getvalue()


def ledger_tsv_text(rows, total):
    """Tab-separated - what spreadsheets expect on the clipboard."""
    return "\r\n".join("\t".join(row) for row in ledger_table(rows, total)) + "\r\n"


def write_csv(rows, total, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        fh.write(ledger_csv_text(rows, total))
