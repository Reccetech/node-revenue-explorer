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


if __name__ == "__main__":
    unittest.main()
