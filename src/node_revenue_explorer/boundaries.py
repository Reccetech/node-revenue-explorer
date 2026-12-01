"""Find on-chain cutover points: when fee payouts and rewards actually started.

Release dates are not activation dates (bulletin section 2) — use the first
on-chain event instead of assuming a date from release notes.
"""
from .classify import FEE_COLLECTION, NODE_REWARDS, net_transfers
from .mirror import api_get, paginate, ts_dt, ts_key

# Resolved once against live mainnet via --resolve-boundaries on 2026-11-30:
# the first on-chain credit to 0.0.802 (start of regime B / HIP-1259's Fee
# Collection Account). This is a historical fact that cannot change, so it's
# cached here rather than re-resolved over the network on every run (the
# live lookup alone took ~48s against the public mirror node, largely due
# to rate-limit backoff — see the bulletin's own "scale warning"). The
# result matches one of the v0.70 upgrade windows the bulletin lists
# (2026-02-19 UTC, among Feb 4/18/19/25). Re-run --resolve-boundaries to
# verify against a different mirror node, or if this ever needs auditing.
KNOWN_REGIME_B_CUTOVER = "1771463010.922242314"


def amount_for(tx, account):
    return net_transfers(tx).get(account, 0)


def first_tx(account, direction):
    # 0.0.801 alone can carry thousands of debit entries across ~15 months of daily
    # reward payouts to every node; a larger page size cuts round-trips against the
    # public mirror node, which can otherwise time out on this query even with retries.
    params = {"account.id": account, "type": direction, "order": "asc", "limit": 100}
    sign = 1 if direction == "credit" else -1
    for tx in paginate("/api/v1/transactions", params, "transactions"):
        if sign * amount_for(tx, account) > 0:
            return tx
    return None


def block_for_timestamp(ts):
    data = api_get("/api/v1/blocks", {"timestamp": f"lte:{ts}", "order": "desc", "limit": 1})
    for blk in data.get("blocks") or []:
        rng = blk.get("timestamp") or {}
        lo, hi = rng.get("from"), rng.get("to")
        if lo and ts_key(lo) <= ts_key(ts) and (hi is None or ts_key(ts) <= ts_key(hi)):
            return blk
    data = api_get("/api/v1/blocks", {"timestamp": f"gte:{ts}", "order": "asc", "limit": 1})
    blocks = data.get("blocks") or []
    return blocks[0] if blocks else None


def describe(tx):
    if tx is None:
        return None
    ts = tx["consensus_timestamp"]
    blk = block_for_timestamp(ts)
    return {
        "transaction_id": tx["transaction_id"],
        "consensus_timestamp": ts,
        "consensus_time_utc": ts_dt(ts).isoformat(),
        "block_number": blk["number"] if blk else None,
    }


def resolve_boundaries():
    """Return the first on-chain credit to 0.0.802, first payout debit, and first reward debit."""
    first_credit = first_tx(FEE_COLLECTION, "credit")
    return {
        "first_fee_collection_credit": describe(first_credit),
        "first_fee_payout": describe(first_tx(FEE_COLLECTION, "debit")),
        "first_reward_payout": describe(first_tx(NODE_REWARDS, "debit")),
        "cutover_timestamp": first_credit["consensus_timestamp"] if first_credit else None,
    }
