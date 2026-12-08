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


class IncomingByDayTests(unittest.TestCase):
    def test_sums_every_stream_regardless_of_category(self):
        totals = {
            (date(2026, 1, 1), "node_fee_daily"): [100, 2],
            (date(2026, 1, 1), "other_credit"): [5, 1],
            (date(2026, 1, 2), "reward_0.0.801"): [9000, 1],
        }
        self.assertEqual(income.incoming_by_day(totals), {date(2026, 1, 1): 105, date(2026, 1, 2): 9000})


class FakeMirror:
    """Serves /api/v1/transactions for one node from an in-memory list, honouring
    the same timestamp filters and links.next cursor shape as the real mirror
    node, with a tiny page size so pagination and window splitting get exercised."""

    def __init__(self, txs, page_size=5):
        self.txs = sorted(txs, key=lambda t: income.ts_key(t["consensus_timestamp"]))
        self.page_size = page_size
        self.calls = 0

    def __call__(self, path_or_url, params=None, retries=6):
        from urllib.parse import parse_qsl, urlsplit
        self.calls += 1
        if params is None:
            params = parse_qsl(urlsplit(path_or_url).query)
        lo = hi = None
        for k, v in params:
            if k != "timestamp":
                continue
            op, _, val = v.partition(":")
            if op in ("gte", "gt"):
                lo = (op, income.ts_key(val))
            elif op == "lt":
                hi = income.ts_key(val)
        out = []
        for tx in self.txs:
            key = income.ts_key(tx["consensus_timestamp"])
            if lo and (key < lo[1] or (lo[0] == "gt" and key == lo[1])):
                continue
            if hi and key >= hi:
                continue
            out.append(tx)
        page, rest = out[: self.page_size], out[self.page_size:]
        nxt = None
        if rest:
            last = page[-1]["consensus_timestamp"]
            nxt = f"/api/v1/transactions?account.id={NODE}&type=credit&timestamp=lt:{hi[0]}.{hi[1]:09d}&timestamp=gt:{last}"
        return {"transactions": page, "links": {"next": nxt}}


def _credit(ts, amount=1000, payer=FEE_COLLECTION):
    return {
        "consensus_timestamp": ts,
        "name": "CRYPTOTRANSFER",
        "node": None,
        "transfers": [{"account": payer, "amount": -amount}, {"account": NODE, "amount": amount}],
        "staking_reward_transfers": [],
    }


def _debit(ts, amount=1000, payee="0.0.999"):
    return {
        "consensus_timestamp": ts,
        "name": "CRYPTOTRANSFER",
        "node": None,
        "transfers": [{"account": NODE, "amount": -amount}, {"account": payee, "amount": amount}],
        "staking_reward_transfers": [],
    }


class LiveFetchTests(unittest.TestCase):
    def test_windowed_scan_matches_a_single_cursor_exactly(self):
        # A dense burst inside one hour forces the first window to split; every
        # credit must still be counted exactly once.
        base = income.date_to_epoch("2026-03-01")
        txs = [_credit(f"{base + i * 7}.{i:09d}", amount=i + 1) for i in range(300)]
        txs += [_credit(f"{base + 86400 + 3600 * h}.5", amount=7) for h in range(24)]
        fake = FakeMirror(txs, page_size=5)
        with patch.object(income, "api_get", fake):
            totals, seen = income._live_fetch_ranges(
                NODE, [("2026-03-01", "2026-03-03")], "1000000000.0", "paid", False, 1, False, max_workers=8,
            )
        self.assertEqual(seen, 324)
        self.assertEqual(totals[(date(2026, 3, 1), "node_fee_daily")], [sum(range(1, 301)), 300])
        self.assertEqual(totals[(date(2026, 3, 2), "node_fee_daily")], [7 * 24, 24])

    def test_earned_basis_includes_the_payout_just_after_the_range_and_drops_the_one_at_its_start(self):
        start, end = income.date_to_epoch("2026-03-01"), income.date_to_epoch("2026-03-03")
        txs = [
            _credit(f"{start}.400000000", amount=100),          # pays for Feb 28 -> outside the range
            _credit(f"{start + 86400}.400000000", amount=200),  # pays for Mar 1
            _credit(f"{end}.400000000", amount=300),            # pays for Mar 2 (lands Mar 3 00:00)
            _credit(f"{end + 7200}.0", amount=999),             # Mar 3 02:00 -> outside the range
        ]
        with patch.object(income, "api_get", FakeMirror(txs)):
            totals, _ = income._live_fetch_ranges(
                NODE, [("2026-03-01", "2026-03-03")], "1000000000.0", "earned", False, 1, False, max_workers=4,
            )
        self.assertEqual(dict(totals), {
            (date(2026, 3, 1), "node_fee_daily"): [200, 1],
            (date(2026, 3, 2), "node_fee_daily"): [300, 1],
        })


class LiveFetchOutgoingTests(unittest.TestCase):
    def test_sums_debits_per_day_ignoring_credits(self):
        base = income.date_to_epoch("2026-03-01")
        txs = [
            _debit(f"{base + 10}.0", amount=500),
            _debit(f"{base + 20}.0", amount=250),
            _credit(f"{base + 30}.0", amount=9999),  # a credit must not count as outgoing
            _debit(f"{base + 86400 + 10}.0", amount=100),
        ]
        with patch.object(income, "api_get", FakeMirror(txs)):
            totals = income._live_fetch_outgoing(NODE, [("2026-03-01", "2026-03-03")], max_workers=4)
        self.assertEqual(totals, {
            (date(2026, 3, 1), "outgoing"): [750, 2],
            (date(2026, 3, 2), "outgoing"): [100, 1],
        })

    def test_restricts_to_the_requested_ranges(self):
        base = income.date_to_epoch("2026-03-01")
        txs = [_debit(f"{base + 10}.0", amount=500), _debit(f"{base + 86400 + 10}.0", amount=100)]
        with patch.object(income, "api_get", FakeMirror(txs)):
            totals = income._live_fetch_outgoing(NODE, [("2026-03-01", "2026-03-02")], max_workers=4)
        self.assertEqual(totals, {(date(2026, 3, 1), "outgoing"): [500, 1]})


class OutgoingByDayCacheTests(unittest.TestCase):
    """outgoing_by_day's cache/live-fetch orchestration, mirroring
    income_by_day's own cache-policy tests but for debits."""

    @patch("node_revenue_explorer.income._live_fetch_outgoing")
    @patch("node_revenue_explorer.income.cache_mod")
    def test_cache_fully_covering_the_request_skips_live_fetch(self, mock_cache, mock_live_fetch):
        mock_cache.missing_ranges.return_value = []
        mock_cache.load.return_value = {(date(2026, 1, 1), "outgoing"): [100, 1]}

        result = income.outgoing_by_day(NODE, "2026-01-01", "2026-01-02")

        mock_live_fetch.assert_not_called()
        self.assertEqual(mock_cache.missing_ranges.call_args[0][0], "debit:" + NODE)
        self.assertEqual(result, {date(2026, 1, 1): 100})

    @patch("node_revenue_explorer.income._live_fetch_outgoing")
    def test_gap_is_fetched_and_cached_under_a_synthetic_node_key_not_colliding_with_credits(self, mock_live_fetch):
        mock_live_fetch.return_value = {(date(2026, 1, 1), "outgoing"): [100, 1]}
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            income.outgoing_by_day(NODE, "2026-01-01", "2026-01-02", cache_path=cache_path)
            # The credit cache for this node sees no coverage at all from a debit fetch.
            self.assertEqual(income.cache_mod.covered_ranges(NODE, cache_path), [])
            self.assertEqual(
                income.cache_mod.covered_ranges("debit:" + NODE, cache_path),
                [(date(2026, 1, 1), date(2026, 1, 2))],
            )

    @patch("node_revenue_explorer.income._live_fetch_outgoing")
    def test_unsettled_day_is_returned_but_not_cached(self, mock_live_fetch):
        today = income.datetime.now(income.timezone.utc).date()
        mock_live_fetch.return_value = {(today, "outgoing"): [50, 1]}
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            result = income.outgoing_by_day(NODE, today.isoformat(), (today + income.timedelta(days=1)).isoformat(),
                                             cache_path=cache_path)
            self.assertEqual(result, {today: 50})
            self.assertEqual(income.cache_mod.covered_ranges("debit:" + NODE, cache_path), [])


class IncomeByDayCachePolicyTests(unittest.TestCase):
    @patch("node_revenue_explorer.income._live_fetch_ranges")
    def test_non_canonical_runs_never_read_or_write_the_cache(self, mock_live_fetch):
        mock_live_fetch.return_value = ({(date(2026, 1, 1), "node_fee_daily"): [5, 1]}, 1)
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            for kwargs in ({"basis": "earned"}, {"split_rewards": True}, {"use_cache": False}):
                with patch("node_revenue_explorer.income.get_node", return_value=None):
                    income.income_by_day(NODE, "2026-01-01", "2026-01-02", "1000000000.0",
                                         cache_path=cache_path, show_progress=False, **kwargs)
            self.assertEqual(income.cache_mod.covered_ranges(NODE, cache_path), [])

    @patch("node_revenue_explorer.income._live_fetch_ranges")
    def test_unsettled_days_are_returned_but_never_recorded_as_covered(self, mock_live_fetch):
        today = income.datetime.now(income.timezone.utc).date()
        yesterday = today - income.timedelta(days=2)
        future = today + income.timedelta(days=5)
        mock_live_fetch.return_value = ({
            (yesterday, "node_fee_daily"): [10, 1],
            (today, "query_payment_direct"): [3, 1],
        }, 2)
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            totals, _ = income.income_by_day(NODE, yesterday.isoformat(), future.isoformat(), "1000000000.0",
                                             cache_path=cache_path, show_progress=False)
            covered = income.cache_mod.covered_ranges(NODE, cache_path)
        self.assertIn((today, "query_payment_direct"), totals)
        self.assertIn((yesterday, "node_fee_daily"), totals)
        self.assertTrue(covered)
        self.assertLessEqual(covered[-1][1], today)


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


    @patch("node_revenue_explorer.income._live_fetch_ranges")
    def test_future_end_is_clamped_to_tomorrow(self, mock_live_fetch):
        mock_live_fetch.return_value = ({}, 0)
        today = income.datetime.now(income.timezone.utc).date()
        with TemporaryDirectory() as d:
            income.income_by_day(NODE, today.isoformat(), (today + income.timedelta(days=400)).isoformat(),
                                 "1000000000.0", cache_path=Path(d) / "c.sqlite", show_progress=False)
        fetched_ranges = mock_live_fetch.call_args[0][1]
        self.assertEqual(fetched_ranges[-1][1], (today + income.timedelta(days=1)).isoformat())

    @patch("node_revenue_explorer.income._live_fetch_ranges")
    def test_settled_cutoff_is_taken_before_fetching(self, mock_live_fetch):
        # The fetch "finishes" long after the day ended, but the run started while
        # that day was still in progress: it must not be cached.
        day = date(2026, 3, 1)
        mock_live_fetch.return_value = ({(day, "node_fee_daily"): [1, 1]}, 1)
        with TemporaryDirectory() as d, patch.object(income, "last_settled_day_end", return_value=day):
            cache_path = Path(d) / "c.sqlite"
            totals, _ = income.income_by_day(NODE, "2026-03-01", "2026-03-02", "1000000000.0",
                                             cache_path=cache_path, show_progress=False)
            self.assertEqual(income.cache_mod.covered_ranges(NODE, cache_path), [])
        self.assertEqual(totals[(day, "node_fee_daily")], [1, 1])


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
