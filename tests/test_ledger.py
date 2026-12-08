import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import ledger  # noqa: E402

NODE = "0.0.3"


class BuildLedgerTests(unittest.TestCase):
    @patch("node_revenue_explorer.ledger._fetch_daily_balances")
    @patch("node_revenue_explorer.ledger._fetch_daily_rates")
    @patch("node_revenue_explorer.ledger.outgoing_by_day")
    def test_one_day_with_rate_and_balance(self, mock_outgoing, mock_rates, mock_balances):
        totals = {(date(2026, 11, 1), "node_fee_daily"): [100_000_000, 2]}
        mock_outgoing.return_value = {}
        mock_rates.return_value = {date(2026, 11, 1): 0.05}
        mock_balances.return_value = {date(2026, 11, 1): 70_000_000_000_000}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02", totals)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["date"], date(2026, 11, 1))
        self.assertEqual(row["incoming_tb"], 100_000_000)
        self.assertEqual(row["outgoing_tb"], 0)
        self.assertEqual(row["net_tb"], 100_000_000)
        self.assertEqual(row["usd_per_hbar"], 0.05)
        self.assertAlmostEqual(row["income_usd"], 0.05)  # 1 HBAR * $0.05
        self.assertEqual(row["balance_tb"], 70_000_000_000_000)
        self.assertEqual(total["net_tb"], 100_000_000)
        self.assertAlmostEqual(total["income_usd"], 0.05)

    @patch("node_revenue_explorer.ledger._fetch_daily_balances")
    @patch("node_revenue_explorer.ledger._fetch_daily_rates")
    @patch("node_revenue_explorer.ledger.outgoing_by_day")
    def test_net_is_incoming_minus_outgoing(self, mock_outgoing, mock_rates, mock_balances):
        totals = {(date(2026, 11, 1), "node_fee_daily"): [500, 1]}
        mock_outgoing.return_value = {date(2026, 11, 1): 200}
        mock_rates.return_value = {}
        mock_balances.return_value = {}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02", totals)

        self.assertEqual(rows[0]["net_tb"], 300)
        self.assertEqual(total["net_tb"], 300)

    @patch("node_revenue_explorer.ledger._fetch_daily_balances")
    @patch("node_revenue_explorer.ledger._fetch_daily_rates")
    @patch("node_revenue_explorer.ledger.outgoing_by_day")
    def test_missing_rate_on_any_day_makes_the_total_income_none(self, mock_outgoing, mock_rates, mock_balances):
        totals = {
            (date(2026, 11, 1), "node_fee_daily"): [100, 1],
            (date(2026, 11, 2), "node_fee_daily"): [100, 1],
        }
        mock_outgoing.return_value = {}
        mock_rates.return_value = {date(2026, 11, 1): 0.05}  # day 2's rate missing
        mock_balances.return_value = {}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-03", totals)

        self.assertIsNotNone(rows[0]["income_usd"])
        self.assertIsNone(rows[1]["income_usd"])
        self.assertIsNone(total["income_usd"])  # can't sum a column with a gap in it

    @patch("node_revenue_explorer.ledger._fetch_daily_balances")
    @patch("node_revenue_explorer.ledger._fetch_daily_rates")
    @patch("node_revenue_explorer.ledger.outgoing_by_day")
    def test_a_day_with_no_activity_still_gets_a_row(self, mock_outgoing, mock_rates, mock_balances):
        mock_outgoing.return_value = {}
        mock_rates.return_value = {}
        mock_balances.return_value = {}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02", {})

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["net_tb"], 0)
        self.assertEqual(total["net_tb"], 0)


class FetchDailyHelperTests(unittest.TestCase):
    """_fetch_daily's cache/fetch split, isolated from the mirror node and
    the cache module (shared by _fetch_daily_rates and _fetch_daily_balances)."""

    def test_settled_days_come_from_cache_and_are_never_refetched(self):
        loader_calls = []
        fetch_calls = []

        def loader(dates):
            loader_calls.append(dates)
            return {d: 1.0 for d in dates}

        def fetch_one(d):
            fetch_calls.append(d)
            return 2.0

        values = ledger._fetch_daily(
            [date(2000, 1, 1)], None, loader=loader, fetch_one=fetch_one, storer=lambda fresh: None,
        )
        self.assertEqual(values, {date(2000, 1, 1): 1.0})
        self.assertEqual(fetch_calls, [])

    def test_missing_days_are_fetched_and_stored_only_if_settled(self):
        stored = {}
        unsettled_day = ledger.last_settled_day_end()  # the first *not*-settled day

        values = ledger._fetch_daily(
            [unsettled_day], None,
            loader=lambda ds: {},
            fetch_one=lambda d: 3.0,
            storer=lambda fresh: stored.update(fresh),
        )
        self.assertEqual(values, {unsettled_day: 3.0})
        self.assertEqual(stored, {})  # not settled yet - must not be cached

    def test_a_none_result_is_dropped_not_stored_as_none(self):
        stored = {}
        values = ledger._fetch_daily(
            [date(2000, 1, 1)], None, loader=lambda ds: {}, fetch_one=lambda d: None,
            storer=lambda fresh: stored.update(fresh),
        )
        self.assertEqual(values, {})
        self.assertEqual(stored, {})


if __name__ == "__main__":
    unittest.main()
