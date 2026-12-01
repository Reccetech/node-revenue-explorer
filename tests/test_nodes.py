import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import nodes  # noqa: E402


class NodeCompanyTests(unittest.TestCase):
    def test_parses_hosted_by_format(self):
        self.assertEqual(nodes.node_company({"description": "Hosted by LG | Singapore"}), "LG")

    def test_parses_company_name_with_internal_pipe_free_text(self):
        self.assertEqual(
            nodes.node_company({"description": "Hosted by Deutsche Telekom | Berlin, Germany"}),
            "Deutsche Telekom",
        )

    def test_falls_back_to_raw_description_when_format_does_not_match(self):
        self.assertEqual(nodes.node_company({"description": "Some other free text"}), "Some other free text")

    def test_returns_none_when_no_description(self):
        self.assertIsNone(nodes.node_company({"description": None}))
        self.assertIsNone(nodes.node_company({}))


class NodeDirectoryTests(unittest.TestCase):
    @patch("node_revenue_explorer.nodes.all_nodes")
    def test_sorted_by_node_id_with_company_parsed(self, mock_all_nodes):
        mock_all_nodes.return_value = [
            {"node_account_id": "0.0.4", "node_id": 1, "description": "Hosted by Swirlds | Iowa, USA"},
            {"node_account_id": "0.0.3", "node_id": 0, "description": "Hosted by LG | Singapore"},
            {"node_account_id": None, "node_id": 99, "description": "Hosted by Nobody | Nowhere"},
        ]
        directory = nodes.node_directory()
        self.assertEqual(
            directory,
            [
                {"account": "0.0.3", "node_id": 0, "company": "LG"},
                {"account": "0.0.4", "node_id": 1, "company": "Swirlds"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
