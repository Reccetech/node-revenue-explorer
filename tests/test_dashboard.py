import json
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import cache, dashboard  # noqa: E402

NODE = "0.0.3"
OTHER = "0.0.4"


class GatherEmbeddedRowsTests(unittest.TestCase):
    def test_gathers_cached_rows_across_multiple_nodes(self):
        with TemporaryDirectory() as cache_dir:
            cache_path = Path(cache_dir) / "c.sqlite"
            cache.store(NODE, "2026-10-01", "2026-10-02", {(date(2026, 10, 1), "node_fee_daily"): [1000, 1]}, cache_path=cache_path)
            cache.store(OTHER, "2026-10-01", "2026-10-02", {(date(2026, 10, 1), "node_fee_daily"): [2000, 1]}, cache_path=cache_path)
            cache.store(NODE, "2026-11-01", "2026-11-02", {(date(2026, 11, 1), "node_fee_daily"): [500, 1]}, cache_path=cache_path)

            rows = dashboard.gather_embedded_rows(cache_path=cache_path)

            nodes_present = {r[0] for r in rows}
            self.assertEqual(nodes_present, {NODE, OTHER})
            self.assertIn([NODE, "2026-10-01", "node_fee_daily", 1000, 1], rows)
            self.assertIn([OTHER, "2026-10-01", "node_fee_daily", 2000, 1], rows)
            self.assertIn([NODE, "2026-11-01", "node_fee_daily", 500, 1], rows)

    def test_empty_cache_returns_no_rows(self):
        with TemporaryDirectory() as cache_dir:
            cache_path = Path(cache_dir) / "c.sqlite"
            rows = dashboard.gather_embedded_rows(cache_path=cache_path)
            self.assertEqual(rows, [])


class RenderDashboardTests(unittest.TestCase):
    def test_embeds_valid_json_payload_and_no_external_resources(self):
        rows = [[NODE, "2026-11-01", "node_fee_daily", 1000, 1]]
        directory = [
            {"account": NODE, "node_id": 0, "company": "LG"},
            {"account": OTHER, "node_id": 1, "company": "Swirlds"},
        ]
        html_text = dashboard.render_dashboard(rows, "1000000000.0", "https://mainnet.mirrornode.hedera.com", directory)

        self.assertNotIn("http://", html_text.replace("https://mainnet.mirrornode.hedera.com", ""))
        self.assertNotIn("<script src=", html_text)
        self.assertNotIn("<link ", html_text)

        start = html_text.index('<script type="application/json" id="embedded-data">') + len(
            '<script type="application/json" id="embedded-data">'
        )
        end = html_text.index("</script>", start)
        payload = json.loads(html_text[start:end])

        self.assertEqual(payload["rows"], rows)
        self.assertEqual(payload["cutoverTs"], "1000000000.0")
        self.assertEqual(payload["nodeDirectory"], directory)
        self.assertIn("node_fee_daily", payload["category"])

        self.assertIn("What do the Income categories mean?", html_text)
        self.assertIn("Hedera Node Revenue Explorer", html_text)
        self.assertIn('id="theme-toggle"', html_text)

    def test_embeds_coverage_rate_and_defaults(self):
        coverage = {NODE: [["2026-11-01", "2026-11-08"]]}
        rate = {"current_rate": {"cent_equivalent": 150000, "hbar_equivalent": 30000, "expiration_time": 1}}
        html_text = dashboard.render_dashboard(
            [], "1000000000.0", "https://mainnet.mirrornode.hedera.com", [],
            coverage=coverage, exchange_rate=rate, defaults={"node": NODE},
        )
        start = html_text.index('<script type="application/json" id="embedded-data">') + len(
            '<script type="application/json" id="embedded-data">'
        )
        payload = json.loads(html_text[start:html_text.index("</script>", start)])
        self.assertEqual(payload["coverage"], coverage)
        self.assertEqual(payload["exchangeRate"], rate)
        self.assertEqual(payload["defaults"], {"node": NODE})

    def test_gathers_coverage_per_node(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            cache.store(NODE, "2026-11-01", "2026-11-03", {}, cache_path=cache_path)
            cache.store(NODE, "2026-11-03", "2026-11-05", {}, cache_path=cache_path)
            self.assertEqual(dashboard.gather_coverage(cache_path), {NODE: [["2026-11-01", "2026-11-05"]]})

    def test_operator_text_cannot_break_out_of_the_embedded_json(self):
        directory = [{"account": NODE, "node_id": 0, "company": "Evil <!--<script> </script><b>Corp"}]
        html_text = dashboard.render_dashboard([], "1000000000.0", "https://mainnet.mirrornode.hedera.com", directory)
        start = html_text.index('<script type="application/json" id="embedded-data">') + len(
            '<script type="application/json" id="embedded-data">'
        )
        raw = html_text[start:html_text.index("</script>", start)]
        self.assertNotIn("<", raw)
        self.assertEqual(json.loads(raw)["nodeDirectory"], directory)

    def test_handles_empty_rows_without_crashing(self):
        html_text = dashboard.render_dashboard([], "1000000000.0", "https://mainnet.mirrornode.hedera.com", [])
        self.assertIn("Node Revenue Explorer", html_text)


if __name__ == "__main__":
    unittest.main()
