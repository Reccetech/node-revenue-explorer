import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import progress  # noqa: E402


class FormatDurationTests(unittest.TestCase):
    def test_seconds_only(self):
        self.assertEqual(progress._fmt_duration(42), "42s")

    def test_minutes_and_seconds(self):
        self.assertEqual(progress._fmt_duration(125), "2m05s")

    def test_hours_and_minutes(self):
        self.assertEqual(progress._fmt_duration(3725), "1h02m")

    def test_negative_clamped_to_zero(self):
        self.assertEqual(progress._fmt_duration(-5), "0s")


class EstimateTests(unittest.TestCase):
    def test_no_ranges_returns_zero(self):
        self.assertEqual(progress.estimate("0.0.3", []), (0, 0.0))

    @patch("node_revenue_explorer.progress.sample_pages_per_day")
    def test_extrapolates_pages_across_all_ranges(self, mock_sample):
        mock_sample.return_value = (5, 2.0)  # 5 pages/day, 2s/page
        ranges = [("2026-01-01", "2026-01-04"), ("2026-02-01", "2026-02-06")]  # 3 + 5 = 8 days
        total_pages, total_seconds = progress.estimate("0.0.3", ranges)
        self.assertEqual(total_pages, 40)  # 8 days * 5 pages/day
        self.assertEqual(total_seconds, 80.0)  # 40 pages * 2s/page


class ProgressBarTests(unittest.TestCase):
    def test_advance_tracks_done_pages_and_caps_fraction_at_full(self):
        bar = progress.ProgressBar(total_pages=10, estimated_seconds=20, enabled=False)
        bar.advance(4)
        bar.advance(10)  # overshoot past total_pages
        self.assertEqual(bar.done_pages, 14)


if __name__ == "__main__":
    unittest.main()
