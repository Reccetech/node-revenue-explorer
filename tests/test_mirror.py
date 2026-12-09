import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import mirror  # noqa: E402


class ConfigurePoolTests(unittest.TestCase):
    def test_mounts_adapters_sized_to_the_requested_pool(self):
        mirror.configure_pool(42)
        https_adapter = mirror.session.get_adapter("https://mainnet.mirrornode.hedera.com")
        self.assertEqual(https_adapter._pool_maxsize, 42)
        http_adapter = mirror.session.get_adapter("http://example.com")
        self.assertEqual(http_adapter._pool_maxsize, 42)
        mirror.configure_pool(20)  # restore the module default for any other test relying on it


class ApiGetRetryTests(unittest.TestCase):
    def test_retries_past_a_network_timeout(self):
        # Found via a real failure: a live --resolve-boundaries run hit a
        # ReadTimeout scanning deep history and crashed instead of retrying.
        ok_response = MagicMock(status_code=200)
        ok_response.json.return_value = {"ok": True}

        with patch.object(mirror.session, "get", side_effect=[requests.exceptions.ReadTimeout("boom"), ok_response]):
            with patch("time.sleep"):
                result = mirror.api_get("/api/v1/network/nodes")

        self.assertEqual(result, {"ok": True})

    def test_gives_up_after_exhausting_retries_on_repeated_timeouts(self):
        with patch.object(mirror.session, "get", side_effect=requests.exceptions.ConnectionError("down")):
            with patch("time.sleep"):
                with self.assertRaises(RuntimeError):
                    mirror.api_get("/api/v1/network/nodes", retries=2)

    @patch("node_revenue_explorer.mirror.time.sleep")
    @patch("node_revenue_explorer.mirror.session")
    def test_persistent_server_errors_raise_runtime_error_not_http_error(self, mock_session, _sleep):
        resp = MagicMock(status_code=503)
        mock_session.get.return_value = resp
        with self.assertRaises(RuntimeError):
            mirror.api_get("/api/v1/transactions", retries=3)
        self.assertEqual(mock_session.get.call_count, 3)


class ExchangeRateTests(unittest.TestCase):
    RAW = {
        "current_rate": {"cent_equivalent": 152663, "hbar_equivalent": 30000, "expiration_time": 1000},
        "next_rate": {"cent_equivalent": 152031, "hbar_equivalent": 30000, "expiration_time": 2000},
    }

    def test_uses_current_rate_until_it_expires(self):
        self.assertAlmostEqual(mirror.usd_per_hbar(self.RAW, 999), 0.0508877, places=6)

    def test_switches_to_next_rate_at_expiration(self):
        self.assertAlmostEqual(mirror.usd_per_hbar(self.RAW, 1000), 0.0506770, places=6)

    def test_missing_rate_returns_none(self):
        self.assertIsNone(mirror.usd_per_hbar({}, 0))

    @patch("node_revenue_explorer.mirror.api_get", side_effect=RuntimeError("down"))
    def test_exchange_rate_never_raises(self, _api_get):
        self.assertIsNone(mirror.exchange_rate())

    @patch("node_revenue_explorer.mirror.api_get")
    def test_exchange_rate_at_passes_the_timestamp_through(self, mock_api_get):
        mock_api_get.return_value = self.RAW
        rate = mirror.exchange_rate_at(1500)
        self.assertAlmostEqual(rate, 0.0506770, places=6)
        mock_api_get.assert_called_once_with(
            "/api/v1/network/exchangerate", {"timestamp": "1500.000000000"}, retries=2,
        )

    @patch("node_revenue_explorer.mirror.api_get", side_effect=RuntimeError("down"))
    def test_exchange_rate_at_never_raises(self, _api_get):
        self.assertIsNone(mirror.exchange_rate_at(1500))


class BalanceAtTests(unittest.TestCase):
    @patch("node_revenue_explorer.mirror.api_get")
    def test_returns_the_first_balance_row(self, mock_api_get):
        mock_api_get.return_value = {"balances": [{"account": "0.0.3", "balance": 12345}]}
        self.assertEqual(mirror.balance_at("0.0.3", 1500), 12345)
        mock_api_get.assert_called_once_with(
            "/api/v1/balances", {"account.id": "0.0.3", "timestamp": "1500.000000000"}, retries=2,
        )

    @patch("node_revenue_explorer.mirror.api_get")
    def test_returns_none_when_no_balance_row(self, mock_api_get):
        mock_api_get.return_value = {"balances": []}
        self.assertIsNone(mirror.balance_at("0.0.3", 1500))

    @patch("node_revenue_explorer.mirror.api_get", side_effect=RuntimeError("down"))
    def test_balance_at_never_raises(self, _api_get):
        self.assertIsNone(mirror.balance_at("0.0.3", 1500))


class BalanceAtCloseTests(unittest.TestCase):
    @patch("node_revenue_explorer.mirror.paginate")
    @patch("node_revenue_explorer.mirror.api_get")
    def test_adds_transfers_between_the_snapshot_and_the_close(self, mock_api_get, mock_paginate):
        mock_api_get.return_value = {
            "timestamp": "1400.000000001",
            "balances": [{"account": "0.0.3", "balance": 1000}],
        }
        mock_paginate.return_value = iter([
            {"transfers": [{"account": "0.0.3", "amount": 50}, {"account": "0.0.98", "amount": -50}]},
            {"transfers": [{"account": "0.0.3", "amount": -20}, {"account": "0.0.3", "amount": 5}]},
        ])

        self.assertEqual(mirror.balance_at_close("0.0.3", 1500), 1035)

        mock_api_get.assert_called_once_with(
            "/api/v1/balances", {"account.id": "0.0.3", "timestamp": "1499.999999999"},
        )
        params = mock_paginate.call_args[0][1]
        self.assertIn(("timestamp", "gt:1400.000000001"), params)
        self.assertIn(("timestamp", "lte:1499.999999999"), params)

    @patch("node_revenue_explorer.mirror.api_get")
    def test_no_balance_row_means_zero(self, mock_api_get):
        mock_api_get.return_value = {"timestamp": None, "balances": []}
        self.assertEqual(mirror.balance_at_close("0.0.3", 1500), 0)

    @patch("node_revenue_explorer.mirror.api_get", side_effect=RuntimeError("down"))
    def test_raises_when_the_mirror_node_is_unreachable(self, _api_get):
        # Unlike balance_at, a silent None here would become a wrong or blank ledger row.
        with self.assertRaises(RuntimeError):
            mirror.balance_at_close("0.0.3", 1500)


if __name__ == "__main__":
    unittest.main()
