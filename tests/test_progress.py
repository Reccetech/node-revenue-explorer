import sys
import unittest
from pathlib import Path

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


class ProgressBarTests(unittest.TestCase):
    def test_tracks_seconds_scanned_against_total(self):
        bar = progress.ProgressBar(enabled=False)
        bar.set_total(100)
        bar.advance(40)
        bar.advance(60)
        self.assertEqual(bar.done, 100)
        self.assertEqual(bar.total, 100)

    def test_zero_total_never_divides_by_zero(self):
        bar = progress.ProgressBar(enabled=False)
        bar.set_total(0)
        self.assertEqual(bar.total, 1)


if __name__ == "__main__":
    unittest.main()
