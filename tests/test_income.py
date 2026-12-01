import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import income  # noqa: E402

NODE = "0.0.3"
FEE_COLLECTION = "0.0.802"


class ReportDateTests(unittest.TestCase):
    def test_paid_basis_uses_calendar_day(self):
        d = income.report_date("1700000000.0", "node_fee_daily", "paid", 1)
        self.assertEqual(d, income.ts_dt("1700000000.0").date())

    def test_earned_basis_shifts_early_payout_back_a_day(self):
        # 1700006000 is 00:33 UTC on the same calendar day as 1700000000-ish; just assert
        # the shift logic fires for an hour < window and the stream is a period stream.
        ts = "1700002000.0"
        shifted = income.report_date(ts, "node_fee_daily", "earned", 24)
        unshifted = income.report_date(ts, "node_fee_daily", "paid", 24)
        self.assertEqual(shifted, date.fromordinal(unshifted.toordinal() - 1))

    def test_earned_basis_does_not_shift_non_period_streams(self):
        ts = "1700002000.0"
        shifted = income.report_date(ts, "other_credit", "earned", 24)
        unshifted = income.report_date(ts, "other_credit", "paid", 24)
        self.assertEqual(shifted, unshifted)


class NormalizeTransactionIdTests(unittest.TestCase):
    def test_at_sign_form_converted_to_dash_form(self):
        self.assertEqual(
            income.normalize_transaction_id("0.0.3@1700000000.123456789"),
            "0.0.3-1700000000-123456789",
        )

    def test_dash_form_passed_through(self):
        self.assertEqual(
            income.normalize_transaction_id("0.0.3-1700000000-123456789"),
            "0.0.3-1700000000-123456789",
        )


class SummarizeByCategoryTests(unittest.TestCase):
    def test_sums_tinybars_per_category(self):
        totals = {
            (date(2026, 1, 1), "node_fee_daily"): [100, 2],
            (date(2026, 1, 2), "node_fee_daily"): [50, 1],
            (date(2026, 1, 1), "reward_0.0.801"): [9000, 1],
            (date(2026, 1, 1), "staking_reward_0.0.800"): [10, 1],
        }
        result = income.summarize_by_category(totals)
        self.assertEqual(result["fee_revenue"], 150)
        self.assertEqual(result["network_reward"], 9000)
        self.assertEqual(result["staking_reward"], 10)


class IncomeByDayWindowingTests(unittest.TestCase):
    @patch("node_revenue_explorer.income.get_node")
    @patch("node_revenue_explorer.income.paginate")
    def test_concurrent_windows_aggregate_to_the_same_totals_as_one_window(self, mock_paginate, mock_get_node):
        mock_get_node.return_value = None

        def fake_paginate(path, params, key, on_page=None):
            # One fake credit per calendar day within this window's [gte, lt) range,
            # regardless of how the full range was chunked - mirrors how the real
            # mirror node would return every matching transaction for the window.
            gte = int(next(v for k, v in params if k == "timestamp" and v.startswith("gte:")).split(":", 1)[1])
            lt = int(next(v for k, v in params if k == "timestamp" and v.startswith("lt:")).split(":", 1)[1])
            day = income.datetime.fromtimestamp(gte, tz=income.timezone.utc).date()
            txs = []
            while income.date_to_epoch(day.isoformat()) < lt:
                txs.append({
                    "consensus_timestamp": f"{income.date_to_epoch(day.isoformat())}.0",
                    "name": "CRYPTOTRANSFER",
                    "node": None,
                    "transfers": [{"account": FEE_COLLECTION, "amount": -1000}, {"account": NODE, "amount": 1000}],
                    "staking_reward_transfers": [],
                })
                day += income.timedelta(days=1)
            if on_page is not None:
                on_page(1)
            return txs

        mock_paginate.side_effect = fake_paginate

        # Each call gets its own empty cache dir so both are forced through a genuine
        # live fetch (not short-circuited by the other call's cached result), and
        # show_progress=False so the pre-flight sampler never makes a real network call.
        with TemporaryDirectory() as cache_dir_a, TemporaryDirectory() as cache_dir_b:
            # One window covering 10 days vs. 10 separate 1-day windows should total the same.
            single, single_seen = income.income_by_day(
                NODE, "2026-01-01", "2026-01-11", "1000000000.0", window_days=100,
                cache_path=Path(cache_dir_a) / "c.sqlite", show_progress=False,
            )
            chunked, chunked_seen = income.income_by_day(
                NODE, "2026-01-01", "2026-01-11", "1000000000.0", window_days=1,
                cache_path=Path(cache_dir_b) / "c.sqlite", show_progress=False,
            )

        self.assertEqual(single_seen, chunked_seen)
        self.assertEqual(dict(single), dict(chunked))
        self.assertEqual(single_seen, 10)


class IncomeByDaySourcingTests(unittest.TestCase):
    """income_by_day's cache/live-fetch orchestration, isolated from the actual
    HTTP/pagination layer by mocking cache_mod and _live_fetch_ranges directly."""

    @patch("node_revenue_explorer.income._live_fetch_ranges")
    @patch("node_revenue_explorer.income.cache_mod")
    def test_cache_fully_covering_the_request_skips_live_fetch_entirely(self, mock_cache, mock_live_fetch):
        mock_cache.missing_ranges.return_value = []
        mock_cache.load.return_value = {(date(2026, 1, 1), "node_fee_daily"): [1000, 1]}

        totals, seen = income.income_by_day(NODE, "2026-01-01", "2026-01-02", "1000000000.0", show_progress=False)

        mock_live_fetch.assert_not_called()
        mock_cache.store.assert_not_called()
        self.assertEqual(totals, {(date(2026, 1, 1), "node_fee_daily"): [1000, 1]})
        self.assertEqual(seen, 1)

    @patch("node_revenue_explorer.income._live_fetch_ranges")
    @patch("node_revenue_explorer.income.cache_mod")
    def test_gap_triggers_live_fetch_and_is_cached(self, mock_cache, mock_live_fetch):
        mock_cache.missing_ranges.return_value = [("2026-01-01", "2026-01-02")]
        mock_cache.load.return_value = {(date(2026, 1, 1), "node_fee_daily"): [2000, 2]}
        mock_live_fetch.return_value = ({(date(2026, 1, 1), "node_fee_daily"): [2000, 2]}, 2)

        totals, seen = income.income_by_day(NODE, "2026-01-01", "2026-01-02", "1000000000.0", show_progress=False)

        mock_live_fetch.assert_called_once()
        mock_cache.store.assert_called_once()
        self.assertEqual(totals, {(date(2026, 1, 1), "node_fee_daily"): [2000, 2]})
        self.assertEqual(seen, 2)


class LookupTransactionTests(unittest.TestCase):
    def _tx(self, transfers, node=None, name="CRYPTOTRANSFER"):
        return {
            "consensus_timestamp": "2000000000.0",
            "name": name,
            "node": node,
            "transfers": [{"account": a, "amount": amt} for a, amt in transfers],
            "staking_reward_transfers": [],
        }

    @patch("node_revenue_explorer.income.get_node")
    @patch("node_revenue_explorer.income.api_get")
    def test_unrelated_transaction_reports_not_related(self, mock_api_get, mock_get_node):
        mock_api_get.return_value = {"transactions": [self._tx([("0.0.1234", -10), ("0.0.5678", 10)])]}
        mock_get_node.return_value = None  # neither account is a known node

        tx, results, related = income.lookup_transaction("0.0.1234-2000000000-0", "1000000000.0")
        self.assertFalse(related)
        self.assertEqual(results, [])

    @patch("node_revenue_explorer.income.get_node")
    @patch("node_revenue_explorer.income.api_get")
    def test_node_credited_but_not_node_income_is_still_reported(self, mock_api_get, mock_get_node):
        # Real case found against live mainnet data: an HCS topic custom fee happened to
        # credit a node's account directly and credit 0.0.801 too, but 0.0.801 was
        # CREDITED (not debited), so this is not a reward payout — just an unrelated
        # transfer that happens to touch the node account. Must surface as other_credit,
        # not get collapsed into the generic "not related" message (PRD 5.3).
        mock_api_get.return_value = {
            "transactions": [
                self._tx(
                    [("0.0.10122663", -124602), (NODE, 4422), ("0.0.801", 120180)],
                    node=NODE,
                    name="CONSENSUSSUBMITMESSAGE",
                )
            ]
        }
        mock_get_node.side_effect = lambda acct: {"node_account_id": acct} if acct == NODE else None

        tx, results, related = income.lookup_transaction(f"{NODE}-2000000000-0", "1000000000.0")
        self.assertTrue(related)
        self.assertEqual(results, [{"node_account": NODE, "parts": [("other_credit", 4422)]}])

    @patch("node_revenue_explorer.income.get_node")
    @patch("node_revenue_explorer.income.api_get")
    def test_node_fee_transaction_is_related(self, mock_api_get, mock_get_node):
        mock_api_get.return_value = {
            "transactions": [self._tx([(FEE_COLLECTION, -1000), (NODE, 1000)])]
        }
        mock_get_node.side_effect = lambda acct: {"node_account_id": acct} if acct == NODE else None

        tx, results, related = income.lookup_transaction("0.0.3-2000000000-0", "1000000000.0")
        self.assertTrue(related)
        self.assertEqual(results, [{"node_account": NODE, "parts": [("node_fee_daily", 1000)]}])

    @patch("node_revenue_explorer.income.api_get")
    def test_transaction_not_found(self, mock_api_get):
        mock_api_get.return_value = {"transactions": []}
        tx, results, related = income.lookup_transaction("0.0.3-1-0", None)
        self.assertIsNone(tx)
        self.assertFalse(related)


if __name__ == "__main__":
    unittest.main()
