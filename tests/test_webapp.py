import sys
import threading
import unittest
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import webapp  # noqa: E402

NODE = "0.0.3"


class WebappHandlerTests(unittest.TestCase):
    def setUp(self):
        # Bind to 127.0.0.1 only, on an OS-assigned free port (port 0) - the server
        # is local-only by design (PRD section 5.8/webapp.py docstring), never
        # exposed externally.
        self.server = HTTPServer(("127.0.0.1", 0), webapp.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def test_home_page_shows_input_forms(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn('action="/report"', body)
        self.assertIn('action="/transaction"', body)

    @patch("node_revenue_explorer.webapp.build_ledger")
    @patch("node_revenue_explorer.webapp.income_by_day")
    def test_report_endpoint_renders_requested_node_and_prefills_form(self, mock_income_by_day, mock_build_ledger):
        from datetime import date
        mock_income_by_day.return_value = ({(date(2026, 1, 1), "node_fee_daily"): [1000, 1]}, 1)
        mock_build_ledger.return_value = ([], {"incoming_tb": 0, "outgoing_tb": 0, "net_tb": 0, "income_usd": None})

        status, body = self._get(f"/report?node={NODE}&start=2026-01-01&end=2026-01-02")

        self.assertEqual(status, 200)
        mock_income_by_day.assert_called_once()
        self.assertEqual(mock_income_by_day.call_args[0][0], NODE)
        mock_build_ledger.assert_called_once()
        self.assertIn(NODE, body)
        self.assertIn(f'value="{NODE}"', body)  # form is pre-filled for easy resubmission

    def test_report_endpoint_without_node_shows_error_not_a_crash(self):
        status, body = self._get("/report")
        self.assertEqual(status, 200)
        self.assertIn("Enter a node account", body)

    @patch("node_revenue_explorer.webapp.lookup_transaction")
    def test_transaction_endpoint_renders_result(self, mock_lookup):
        mock_lookup.return_value = (None, [], False)

        status, body = self._get("/transaction?tx=0.0.3-1700000000-123456789")

        self.assertEqual(status, 200)
        mock_lookup.assert_called_once()
        self.assertIn("not found", body.lower())

    def test_transaction_endpoint_without_tx_shows_error_not_a_crash(self):
        status, body = self._get("/transaction")
        self.assertEqual(status, 200)
        self.assertIn("Enter a transaction ID", body)


if __name__ == "__main__":
    unittest.main()
