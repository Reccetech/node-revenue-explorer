"""Classify a single credit to a node account into a revenue stream.

Rules come from the council node payment bulletin, section 6. Applied in
order: staking reward first (it rides inside another credit), then whichever
network account was debited (0.0.802 = fee payout, 0.0.801 = reward), then
whether this node submitted the transaction itself (legacy fee / query
payment), else not node income.
"""
from collections import defaultdict

FEE_COLLECTION = "0.0.802"
NODE_REWARDS = "0.0.801"
STAKING_REWARDS = "0.0.800"
TINYBARS_PER_HBAR = 100_000_000

# Accounting category for each stream. This mapping only groups streams by
# economic source; how each category should be treated in financial
# statements or tax returns is a matter for the operator's own accountants.
CATEGORY = {
    "node_fee_legacy": "fee_revenue",
    "node_fee_daily": "fee_revenue",
    "query_payment_direct": "fee_revenue",
    "reward_0.0.801": "network_reward",
    "reward_consensus_node": "network_reward",
    "reward_block_node": "network_reward",
    "fees_and_rewards_combined": "mixed_review",
    "staking_reward_0.0.800": "staking_reward",
    "other_credit": "not_node_income",
}

PERIOD_STREAMS = {
    "node_fee_daily",
    "reward_0.0.801",
    "reward_consensus_node",
    "reward_block_node",
    "fees_and_rewards_combined",
}

STREAM_LABELS = {
    "node_fee_legacy": "Node fee (legacy, per-transaction)",
    "node_fee_daily": "Node fee (daily payout from 0.0.802)",
    "query_payment_direct": "Query payment (direct to node)",
    "reward_0.0.801": "Network reward (consensus + block node, combined)",
    "reward_consensus_node": "Consensus node reward",
    "reward_block_node": "Block node reward",
    "fees_and_rewards_combined": "Fees and rewards combined (needs manual review)",
    "staking_reward_0.0.800": "Staking reward (not node income)",
    "other_credit": "Other credit (not node income)",
}


def net_transfers(tx):
    net = defaultdict(int)
    for t in tx.get("transfers") or []:
        net[t["account"]] += t["amount"]
    return net


def staking_reward_to(tx, account):
    return sum(t["amount"] for t in tx.get("staking_reward_transfers") or [] if t["account"] == account)


def classify(tx, node_account, cutover_ts):
    """Return a list of (stream, tinybars) components for one transaction's credit to node_account."""
    net = net_transfers(tx)
    total = net.get(node_account, 0)
    if total <= 0:
        return []

    parts = []
    stake = min(staking_reward_to(tx, node_account), total)
    if stake > 0:
        parts.append(("staking_reward_0.0.800", stake))
    amount = total - max(stake, 0)
    if amount <= 0:
        return parts

    from_fees = net.get(FEE_COLLECTION, 0) < 0
    from_rewards = net.get(NODE_REWARDS, 0) < 0
    if from_fees and from_rewards:
        stream = "fees_and_rewards_combined"
    elif from_fees:
        stream = "node_fee_daily"
    elif from_rewards:
        stream = "reward_0.0.801"
    else:
        submitted_here = tx.get("node") == node_account
        before_cutover = cutover_ts is None or _before(tx["consensus_timestamp"], cutover_ts)
        if submitted_here and before_cutover:
            stream = "node_fee_legacy"
        elif submitted_here and tx.get("name") == "CRYPTOTRANSFER":
            # Confirmed against Hiero consensus node source (QueryWorkflowImpl
            # submits a query's embedded payment to consensus) and live
            # mainnet data: this is still a direct query-fee credit post-HIP-1259.
            stream = "query_payment_direct"
        else:
            stream = "other_credit"
    parts.append((stream, amount))
    return parts


def _before(ts_a, ts_b):
    from .mirror import ts_key
    return ts_key(ts_a) < ts_key(ts_b)


def is_node_revenue(parts):
    """True if any classified part is actual node income (fee or network reward)."""
    return any(CATEGORY[stream] in ("fee_revenue", "network_reward") for stream, _ in parts)
