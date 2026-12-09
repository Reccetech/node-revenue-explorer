import csv
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer.csv_report import write_csv  # noqa: E402
from node_revenue_explorer.html_report import render_date_range_report, render_transaction_report  # noqa: E402

LEDGER_ROWS = [
    {
        "date": date(2026, 1, 1),
        "incoming_tb": 6_949_000_000,
        "outgoing_tb": 0,
        "net_tb": 6_949_000_000,
        "usd_per_hbar": 0.05,
        "income_usd": 6_949_000_000 / 100_000_000 * 0.05,
        "balance_tb": 50_000_000_000_000,
    },
]
LEDGER_TOTAL = {
    "incoming_tb": 6_949_000_000,
    "outgoing_tb": 0,
    "net_tb": 6_949_000_000,
    "income_usd": 6_949_000_000 / 100_000_000 * 0.05,
}


class HtmlReportTests(unittest.TestCase):
    def test_date_range_report_contains_inputs_and_totals(self):
        html = render_date_range_report(
            "0.0.3", "2026-01-01", "2026-01-02", "https://mainnet.mirrornode.hedera.com",
            LEDGER_ROWS, LEDGER_TOTAL, warnings=["example warning"],
        )
        self.assertIn("0.0.3", html)
        self.assertIn("2026-01-01", html)
        self.assertIn("Daily ledger", html)
        self.assertIn("example warning", html)
        self.assertIn("accounting or tax advice", html)
        self.assertIn("Hedera Node Revenue Explorer", html)
        self.assertIn('class="hero"', html)
        self.assertIn("69.49", html)  # net HBAR (6_949_000_000 tinybars)
        self.assertIn('id="theme-toggle"', html)

    def test_ledger_cells_are_bare_numbers_with_units_in_headers(self):
        html = render_date_range_report(
            "0.0.3", "2026-01-01", "2026-01-02", "https://mainnet.mirrornode.hedera.com",
            LEDGER_ROWS, LEDGER_TOTAL, warnings=[],
        )
        table = html.split('<table class="ledger">')[1].split("</table>")[0]
        self.assertIn("Net (HBAR)", table)
        self.assertIn("Daily Income (USD)", table)
        self.assertIn('<td class="num">69.49000000</td>', table)
        self.assertIn('<td class="num">500000.00000000</td>', table)  # no thousands separator
        self.assertIn('<td class="num">3.47</td>', table)
        cells = re.findall(r'<td class="num">([^<]*)</td>', table)
        for cell in cells:
            self.assertRegex(cell, r"^-?[0-9.]*$")  # no "HBAR", "$" or "," inside a number cell

    def test_report_embeds_csv_and_copy_exports(self):
        html = render_date_range_report(
            "0.0.3", "2026-01-01", "2026-01-02", "https://mainnet.mirrornode.hedera.com",
            LEDGER_ROWS, LEDGER_TOTAL, warnings=[],
        )
        self.assertIn('id="ledger-csv-btn"', html)
        self.assertIn('id="ledger-copy-btn"', html)
        blob = html.split('<script type="application/json" id="ledger-export">')[1].split("</script>")[0]
        data = json.loads(blob)
        self.assertEqual(data["filename"], "0.0.3_2026-01-01_2026-01-02_ledger.csv")
        self.assertTrue(data["csv"].startswith("Date (UTC),Net (HBAR),"))
        self.assertIn("2026-01-01\t69.49000000\t0.05000\t3.47\t", data["tsv"])

    def test_date_range_report_handles_missing_rate_and_balance(self):
        rows = [{
            "date": date(2026, 1, 1), "incoming_tb": 100, "outgoing_tb": 0, "net_tb": 100,
            "usd_per_hbar": None, "income_usd": None, "balance_tb": None,
        }]
        total = {"incoming_tb": 100, "outgoing_tb": 0, "net_tb": 100, "income_usd": None}
        html = render_date_range_report(
            "0.0.3", "2026-01-01", "2026-01-02", "https://mainnet.mirrornode.hedera.com",
            rows, total, warnings=[],
        )
        table = html.split('<table class="ledger">')[1].split("</table>")[0]
        self.assertNotIn("&mdash;", table)  # a missing value is an empty cell, so pasting stays numeric
        self.assertIn('<td class="num"></td>', table)

    def test_transaction_report_not_related(self):
        tx = {"consensus_timestamp": "2000000000.0", "name": "CRYPTOTRANSFER", "node": "0.0.9"}
        html = render_transaction_report(
            "0.0.1-2000000000-0", "https://mainnet.mirrornode.hedera.com", tx, [], False, [],
        )
        self.assertIn("Transaction not related to Node Revenue", html)

    def test_transaction_report_related(self):
        tx = {"consensus_timestamp": "2000000000.0", "name": "CRYPTOTRANSFER", "node": "0.0.3"}
        results = [{"node_account": "0.0.3", "parts": [("node_fee_daily", 1000)]}]
        html = render_transaction_report(
            "0.0.3-2000000000-0", "https://mainnet.mirrornode.hedera.com", tx, results, True, [],
        )
        self.assertNotIn("Transaction not related to Node Revenue", html)
        self.assertIn("0.0.3", html)
        self.assertIn("fee_revenue", html)


class CsvReportTests(unittest.TestCase):
    def test_writes_expected_columns(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "out.csv"
            write_csv(LEDGER_ROWS, LEDGER_TOTAL, path)
            with open(path, newline="") as fh:
                rows = list(csv.reader(fh))
        self.assertEqual(rows[0], [
            "Date (UTC)", "Net (HBAR)", "HBAR Price (USD)", "Daily Income (USD)",
            "Incoming (HBAR)", "Outgoing (HBAR)", "Balance (HBAR)",
        ])
        self.assertEqual(rows[1], [
            "2026-01-01", "69.49000000", "0.05000", "3.47", "69.49000000", "0.00000000", "500000.00000000",
        ])
        self.assertEqual(rows[2][0], "Total")

    def test_handles_missing_rate_and_balance(self):
        rows = [{
            "date": date(2026, 1, 1), "incoming_tb": 100, "outgoing_tb": 0, "net_tb": 100,
            "usd_per_hbar": None, "income_usd": None, "balance_tb": None,
        }]
        total = {"incoming_tb": 100, "outgoing_tb": 0, "net_tb": 100, "income_usd": None}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "out.csv"
            write_csv(rows, total, path)
            with open(path, newline="") as fh:
                data_row = list(csv.reader(fh))[1]
        self.assertEqual(data_row[2], "")  # hbar_price_usd blank, not a crash
        self.assertEqual(data_row[6], "")  # balance_hbar blank


if __name__ == "__main__":
    unittest.main()
