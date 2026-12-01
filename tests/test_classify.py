import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from node_revenue_explorer.classify import classify, is_node_revenue  # noqa: E402

NODE = "0.0.3"
FEE_COLLECTION = "0.0.802"
NODE_REWARDS = "0.0.801"
STAKING_REWARDS = "0.0.800"

BEFORE_CUTOVER = "1000000000.000000001"
AFTER_CUTOVER = "2000000000.000000001"
CUTOVER = "1500000000.000000000"


def tx(consensus_timestamp, transfers, node=None, name="CRYPTOTRANSFER", staking=None):
    return {
        "consensus_timestamp": consensus_timestamp,
        "name": name,
        "node": node,
        "transfers": [{"account": a, "amount": amt} for a, amt in transfers],
        "staking_reward_transfers": [{"account": a, "amount": amt} for a, amt in (staking or [])],
    }


class ClassifyTests(unittest.TestCase):
    def test_no_credit_returns_nothing(self):
        t = tx(AFTER_CUTOVER, [(NODE, -100), ("0.0.98", 100)])
        self.assertEqual(classify(t, NODE, CUTOVER), [])

    def test_node_fee_daily_payout(self):
        t = tx(AFTER_CUTOVER, [(FEE_COLLECTION, -1000), (NODE, 1000)])
        self.assertEqual(classify(t, NODE, CUTOVER), [("node_fee_daily", 1000)])

    def test_network_reward(self):
        t = tx(AFTER_CUTOVER, [(NODE_REWARDS, -500), (NODE, 500)])
        self.assertEqual(classify(t, NODE, CUTOVER), [("reward_0.0.801", 500)])

    def test_fees_and_rewards_combined_is_flagged(self):
        t = tx(AFTER_CUTOVER, [(FEE_COLLECTION, -300), (NODE_REWARDS, -200), (NODE, 500)])
        self.assertEqual(classify(t, NODE, CUTOVER), [("fees_and_rewards_combined", 500)])

    def test_legacy_fee_before_cutover(self):
        t = tx(BEFORE_CUTOVER, [("payer", -1000), (NODE, 100), ("0.0.98", 900)], node=NODE)
        self.assertEqual(classify(t, NODE, CUTOVER), [("node_fee_legacy", 100)])

    def test_query_payment_after_cutover(self):
        t = tx(AFTER_CUTOVER, [("payer", -10), (NODE, 10)], node=NODE, name="CRYPTOTRANSFER")
        self.assertEqual(classify(t, NODE, CUTOVER), [("query_payment_direct", 10)])

    def test_not_submitted_here_is_other_credit(self):
        t = tx(AFTER_CUTOVER, [("payer", -10), (NODE, 10)], node="0.0.4")
        self.assertEqual(classify(t, NODE, CUTOVER), [("other_credit", 10)])

    def test_staking_reward_split_out_of_fee_payout(self):
        t = tx(
            AFTER_CUTOVER,
            [(FEE_COLLECTION, -1000), (NODE, 1200)],
            staking=[(NODE, 200)],
        )
        self.assertEqual(
            classify(t, NODE, CUTOVER),
            [("staking_reward_0.0.800", 200), ("node_fee_daily", 1000)],
        )

    def test_pure_staking_reward(self):
        t = tx(AFTER_CUTOVER, [(STAKING_REWARDS, -50), (NODE, 50)], staking=[(NODE, 50)])
        self.assertEqual(classify(t, NODE, CUTOVER), [("staking_reward_0.0.800", 50)])

    def test_no_cutover_known_defaults_to_legacy(self):
        # Matches the bulletin's original script: an unresolved cutover is treated as
        # "before cutover" rather than silently assuming the newer regime.
        t = tx(BEFORE_CUTOVER, [("payer", -10), (NODE, 10)], node=NODE)
        self.assertEqual(classify(t, NODE, None), [("node_fee_legacy", 10)])

    def test_is_node_revenue(self):
        self.assertTrue(is_node_revenue([("node_fee_daily", 100)]))
        self.assertTrue(is_node_revenue([("reward_0.0.801", 100)]))
        self.assertFalse(is_node_revenue([("staking_reward_0.0.800", 100)]))
        self.assertFalse(is_node_revenue([("other_credit", 100)]))
        self.assertFalse(is_node_revenue([]))


if __name__ == "__main__":
    unittest.main()
