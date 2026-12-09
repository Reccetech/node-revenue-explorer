import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import ledger  # noqa: E402

NODE = "0.0.3"


OCT31, NOV1, NOV2 = date(2026, 10, 31), date(2026, 11, 1), date(2026, 11, 2)


@patch("node_revenue_explorer.ledger.mirror.log")
@patch("node_revenue_explorer.ledger._fetch_daily_balances")
@patch("node_revenue_explorer.ledger._fetch_daily_rates")
@patch("node_revenue_explorer.ledger.outgoing_by_day")
class BuildLedgerTests(unittest.TestCase):
    def test_one_day_derived_from_two_closing_balances(self, mock_outgoing, mock_rates, mock_balances, _log):
        mock_outgoing.return_value = {}
        mock_rates.return_value = {NOV1: 0.05}
        mock_balances.return_value = {OCT31: 70_000_000_000_000, NOV1: 70_000_100_000_000}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02")

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["date"], NOV1)
        self.assertEqual(row["net_tb"], 100_000_000)
        self.assertEqual(row["incoming_tb"], 100_000_000)
        self.assertEqual(row["outgoing_tb"], 0)
        self.assertEqual(row["usd_per_hbar"], 0.05)
        self.assertAlmostEqual(row["income_usd"], 0.05)  # 1 HBAR * $0.05
        self.assertEqual(row["balance_tb"], 70_000_100_000_000)
        self.assertEqual(total["net_tb"], 100_000_000)
        self.assertAlmostEqual(total["income_usd"], 0.05)
        self.assertEqual(total["unpriced_days"], [])
        # The opening balance (the close before start) is fetched too.
        self.assertEqual(mock_balances.call_args[0][1], [OCT31, NOV1])

    def test_incoming_is_balance_change_plus_outgoing(self, mock_outgoing, mock_rates, mock_balances, _log):
        # 1,000 in and 800 sent out (e.g. HBAR moved to an exchange): the balance rises by 200,
        # and incoming must come back as the full 1,000.
        mock_outgoing.return_value = {NOV1: 800}
        mock_rates.return_value = {NOV1: 0.05}
        mock_balances.return_value = {OCT31: 5_000, NOV1: 5_200}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02")

        self.assertEqual(rows[0]["net_tb"], 200)
        self.assertEqual(rows[0]["incoming_tb"], 1_000)
        self.assertEqual(rows[0]["outgoing_tb"], 800)
        self.assertEqual(total["incoming_tb"] - total["outgoing_tb"], total["net_tb"])

    def test_missing_rate_leaves_a_gap_and_is_reported(self, mock_outgoing, mock_rates, mock_balances, _log):
        mock_outgoing.return_value = {}
        mock_rates.return_value = {NOV1: 0.05}  # day 2's rate missing
        mock_balances.return_value = {OCT31: 0, NOV1: 100, NOV2: 200}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-03")

        self.assertIsNotNone(rows[0]["income_usd"])
        self.assertIsNone(rows[1]["income_usd"])
        self.assertIsNone(total["income_usd"])  # can't sum a column with a gap in it
        self.assertEqual(total["unpriced_days"], [NOV2])
        warnings = ledger.ledger_warnings(total)
        self.assertEqual(len(warnings), 1)
        self.assertIn("2026-11-02", warnings[0])

    def test_missing_balance_is_an_error_not_a_blank_row(self, mock_outgoing, mock_rates, mock_balances, _log):
        mock_outgoing.return_value = {}
        mock_rates.return_value = {NOV1: 0.05}
        mock_balances.return_value = {NOV1: 100}  # opening balance (Oct 31) missing

        with self.assertRaises(ledger.LedgerDataUnavailable) as ctx:
            ledger.build_ledger(NODE, "2026-11-01", "2026-11-02")
        self.assertIn("2026-10-31", str(ctx.exception))
        self.assertIsInstance(ctx.exception, RuntimeError)  # so cli.main's friendly handler catches it

    def test_a_day_with_no_activity_still_gets_a_row(self, mock_outgoing, mock_rates, mock_balances, _log):
        mock_outgoing.return_value = {}
        mock_rates.return_value = {}
        mock_balances.return_value = {OCT31: 42, NOV1: 42}

        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-02")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["net_tb"], 0)
        self.assertEqual(rows[0]["incoming_tb"], 0)
        self.assertEqual(total["net_tb"], 0)

    def test_empty_range(self, mock_outgoing, mock_rates, mock_balances, _log):
        rows, total = ledger.build_ledger(NODE, "2026-11-01", "2026-11-01")
        self.assertEqual(rows, [])
        mock_balances.assert_not_called()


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

    def test_a_failed_day_gets_a_second_pass(self):
        attempts = []

        def flaky(d):
            attempts.append(d)
            if len(attempts) == 1:
                raise RuntimeError("giving up after retries")  # e.g. HTTP 429 throughout
            return 7.0

        stored = {}
        values = ledger._fetch_daily(
            [date(2000, 1, 1)], None, loader=lambda ds: {}, fetch_one=flaky,
            storer=lambda fresh: stored.update(fresh),
        )
        self.assertEqual(values, {date(2000, 1, 1): 7.0})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(stored, {date(2000, 1, 1): 7.0})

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
