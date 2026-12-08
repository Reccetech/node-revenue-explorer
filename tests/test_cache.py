import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer import cache  # noqa: E402

NODE = "0.0.3"


class MergeRangesTests(unittest.TestCase):
    def test_merges_overlapping_and_adjacent_ranges(self):
        a, b, c, d = date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 10), date(2026, 1, 20)
        merged = cache._merge_ranges([(a, b), (c, d), (date(2026, 2, 1), date(2026, 2, 5))])
        self.assertEqual(merged, [(a, d), (date(2026, 2, 1), date(2026, 2, 5))])

    def test_leaves_disjoint_ranges_separate(self):
        merged = cache._merge_ranges([(date(2026, 1, 1), date(2026, 1, 5)), (date(2026, 2, 1), date(2026, 2, 5))])
        self.assertEqual(len(merged), 2)


class MissingRangesTests(unittest.TestCase):
    def test_whole_range_missing_when_nothing_cached(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            gaps = cache.missing_ranges(NODE, "2026-01-01", "2026-01-10", cache_path=cache_path)
            self.assertEqual(gaps, [("2026-01-01", "2026-01-10")])

    def test_previously_cached_range_is_not_refetched(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            cache.store(NODE, "2026-11-20", "2026-11-25", {}, cache_path=cache_path)
            gaps = cache.missing_ranges(NODE, "2026-11-01", "2026-11-30", cache_path=cache_path)
            self.assertEqual(gaps, [("2026-11-01", "2026-11-20"), ("2026-11-25", "2026-11-30")])


class StoreAndLoadTests(unittest.TestCase):
    def test_round_trips_records(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            totals = {(date(2026, 11, 1), "node_fee_daily"): [1000, 1]}
            cache.store(NODE, "2026-11-01", "2026-11-02", totals, cache_path=cache_path)

            loaded = cache.load(NODE, "2026-11-01", "2026-11-02", cache_path=cache_path)
            self.assertEqual(loaded, totals)

    def test_store_twice_for_same_day_replaces_rather_than_doubling(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            cache.store(NODE, "2026-11-01", "2026-11-02", {(date(2026, 11, 1), "node_fee_daily"): [1000, 1]}, cache_path=cache_path)
            cache.store(NODE, "2026-11-01", "2026-11-02", {(date(2026, 11, 1), "node_fee_daily"): [2000, 2]}, cache_path=cache_path)

            loaded = cache.load(NODE, "2026-11-01", "2026-11-02", cache_path=cache_path)
            self.assertEqual(loaded, {(date(2026, 11, 1), "node_fee_daily"): [2000, 2]})


class DailyRateTests(unittest.TestCase):
    def test_round_trips_and_is_node_independent(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            cache.store_daily_rates({date(2026, 11, 1): 0.0717, date(2026, 11, 2): 0.0696}, cache_path=cache_path)

            loaded = cache.load_daily_rates([date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)], cache_path=cache_path)
            self.assertEqual(loaded, {date(2026, 11, 1): 0.0717, date(2026, 11, 2): 0.0696})

    def test_empty_dates_list_short_circuits(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            self.assertEqual(cache.load_daily_rates([], cache_path=cache_path), {})


class DailyBalanceTests(unittest.TestCase):
    def test_round_trips_per_node(self):
        with TemporaryDirectory() as d:
            cache_path = Path(d) / "c.sqlite"
            cache.store_daily_balances(NODE, {date(2026, 11, 1): 70_379_857_831_630}, cache_path=cache_path)
            cache.store_daily_balances("0.0.4", {date(2026, 11, 1): 99_999}, cache_path=cache_path)

            loaded = cache.load_daily_balances(NODE, [date(2026, 11, 1)], cache_path=cache_path)
            self.assertEqual(loaded, {date(2026, 11, 1): 70_379_857_831_630})


if __name__ == "__main__":
    unittest.main()
