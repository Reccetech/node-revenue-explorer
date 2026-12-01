"""Split a combined 0.0.801 reward credit into consensus-node and block-node parts.

HIP-1064 pays every eligible active node the same consensus node reward in a
distribution (any fee-fee adjustment is averaged across all nodes, never
based on one node's own fees). So on any day where at least one rewarded node
has no eligible block node, the smallest credit in that distribution is the
consensus-node-only amount, and anything above it on another node is block
node reward. See bulletin section 5.2.
"""
from collections import defaultdict
from datetime import datetime, timezone

from .classify import NODE_REWARDS, staking_reward_to
from .mirror import log, paginate, ts_dt, ts_key
from .nodes import associated_ids, get_node, node_accounts

# HIP-1357 (block node rewards) shipped in v0.73, mainnet May 20, 2026.
# Rewards before this date are consensus node only.
BLOCK_REWARDS_START = datetime(2026, 5, 20, tzinfo=timezone.utc).date()

_BASELINE = {}


def reward_baseline(reward_ts, window_s=600):
    day = ts_dt(reward_ts).date()
    if day in _BASELINE:
        return _BASELINE[day]
    sec = ts_key(reward_ts)[0]
    params = [
        ("account.id", NODE_REWARDS),
        ("type", "debit"),
        ("timestamp", f"gte:{sec - window_s}"),
        ("timestamp", f"lte:{sec + window_s}"),
        ("order", "asc"),
        ("limit", 100),
    ]
    nodes = node_accounts()
    credits = defaultdict(int)
    for tx in paginate("/api/v1/transactions", params, "transactions"):
        for t in tx.get("transfers") or []:
            if t["account"] in nodes and t["amount"] > 0:
                credits[t["account"]] += t["amount"] - max(staking_reward_to(tx, t["account"]), 0)
    vals = sorted(v for v in credits.values() if v > 0)
    result = (vals[0], len(vals), len(set(vals))) if vals else (None, 0, 0)
    _BASELINE[day] = result
    return result


def split_reward(tx, amount, node_has_block_node):
    if ts_dt(tx["consensus_timestamp"]).date() < BLOCK_REWARDS_START:
        return [("reward_consensus_node", amount)]
    base, n_paid, n_distinct = reward_baseline(tx["consensus_timestamp"])
    if base is None:
        return [("reward_0.0.801", amount)]
    if n_distinct == 1 and node_has_block_node:
        log(
            f"WARNING {tx['consensus_timestamp']}: all {n_paid} rewarded nodes were paid the same; "
            "cannot separate block node reward. Booked as reward_0.0.801."
        )
        return [("reward_0.0.801", amount)]
    if amount <= base:
        return [("reward_consensus_node", amount)]
    return [("reward_consensus_node", base), ("reward_block_node", amount - base)]


def node_has_associated_block_node(node_account):
    node = get_node(node_account)
    return bool(node and associated_ids(node))
