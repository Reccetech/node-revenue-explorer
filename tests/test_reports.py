import csv
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer.csv_report import write_csv  # noqa: E402
from node_revenue_explorer.html_report import render_date_range_report, render_transaction_report  # noqa: E402
from node_revenue_explorer.income import summarize_by_category  # noqa: E402


class HtmlReportTests(unittest.TestCase):
    def test_date_range_report_contains_inputs_and_totals(self):
        totals = {
            (date(2026, 1, 1), "node_fee_daily"): [100_000_000, 3],
            (date(2026, 1, 1), "reward_0.0.801"): [6_849_000_000, 1],
        }
        html = render_date_range_report(
            "0.0.3", "2026-01-01", "2026-01-02", "paid", "https://mainnet.mirrornode.hedera.com",
            totals, summarize_by_category(totals), transactions_scanned=4, cutover="1700000000.0",
            warnings=["example warning"],
        )
        self.assertIn("0.0.3", html)
        self.assertIn("2026-01-01", html)
        self.assertIn("fee_revenue", html)
        self.assertIn("network_reward", html)
        self.assertIn("example warning", html)
        self.assertIn("accounting or tax advice", html)
        self.assertIn("What do the Income categories mean?", html)
        self.assertIn("mixed_review", html)
        self.assertIn("Hedera Node Revenue Explorer", html)
        self.assertIn('class="hero"', html)
        self.assertIn('class="stat-tiles"', html)
        self.assertIn('badge-fee_revenue', html)
        self.assertIn('id="theme-toggle"', html)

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
        totals = {(date(2026, 1, 1), "node_fee_daily"): [100_000_000, 2]}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "out.csv"
            write_csv(totals, path)
            with open(path, newline="") as fh:
                rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["date_utc", "stream", "category", "tinybars", "hbar", "transactions"])
        self.assertEqual(rows[1], ["2026-01-01", "node_fee_daily", "fee_revenue", "100000000", "1.00000000", "2"])


if __name__ == "__main__":
    unittest.main()
