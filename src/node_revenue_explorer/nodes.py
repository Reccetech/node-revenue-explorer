"""Address book helpers: node accounts, registered nodes, reward eligibility."""
import re

from .mirror import paginate

_NODES = None

# The mirror node's /api/v1/network/nodes "description" field is operator-supplied
# free text, almost always "Hosted by <company> | <location>" (checked live against
# all 31 active mainnet nodes) but not a guaranteed format - node_company() falls
# back to the raw description, then to None, rather than assuming the pattern.
_DESCRIPTION_RE = re.compile(r"^\s*Hosted by\s+(.+?)\s*\|\s*(.+?)\s*$")


def all_nodes():
    global _NODES
    if _NODES is None:
        _NODES = list(paginate("/api/v1/network/nodes", {"limit": 100}, "nodes"))
    return _NODES


def node_accounts():
    return {n.get("node_account_id") for n in all_nodes() if n.get("node_account_id")}


def node_company(node):
    """Best-effort operator/company name from the node's free-text description."""
    desc = (node.get("description") or "").strip()
    m = _DESCRIPTION_RE.match(desc)
    if m:
        return m.group(1)
    return desc or None


def node_directory():
    """Every active node account, sorted by node_id, for display purposes
    (e.g. the dashboard's node picker): [{"account", "node_id", "company"}, ...].
    Re-fetched fresh each time all_nodes() is first called in a process, so a
    tool invocation always reflects the current live network, not a stale list."""
    out = []
    for n in all_nodes():
        account = n.get("node_account_id")
        if not account:
            continue
        out.append({"account": account, "node_id": n.get("node_id"), "company": node_company(n)})
    out.sort(key=lambda d: (d["node_id"] is None, d["node_id"]))
    return out


def get_node(node_account):
    return next((n for n in all_nodes() if n.get("node_account_id") == node_account), None)


def associated_ids(node):
    out = []
    for item in node.get("associated_registered_nodes") or []:
        out.append(item.get("registered_node_id") if isinstance(item, dict) else item)
    return out


def has_publish_endpoint(registered_node):
    for ep in registered_node.get("service_endpoints") or []:
        apis = (ep.get("block_node") or {}).get("endpoint_apis") or []
        if ep.get("type") == "BLOCK_NODE" and "PUBLISH" in apis:
            return True
    return False


def check_eligibility(node_account):
    """Print a human-readable reward eligibility check; return True if no warnings were raised."""
    node = get_node(node_account)
    if node is None:
        print(f"Node account {node_account} not found in /api/v1/network/nodes")
        return False

    ok = True
    dr = node.get("decline_reward")
    print(f"Node id {node.get('node_id')} account {node_account}")
    print(f"  decline_reward: {dr}")
    if dr is None:
        print("  WARNING: decline_reward not reported by this mirror node; cannot confirm opt-in.")
        ok = False
    elif dr:
        print("  WARNING: rewards are declined. Neither the consensus node nor the block node reward will be paid.")
        ok = False

    ids = associated_ids(node)
    print(f"  associated registered nodes: {ids or 'none'}")
    if not ids:
        print("  NOTE: no registered node association; not eligible for block node rewards.")
        return ok

    publish_found = False
    for rid in ids:
        found = list(paginate("/api/v1/network/registered-nodes", {"registerednode.id": f"eq:{rid}", "limit": 1}, "registered_nodes"))
        if not found:
            print(f"  registered node {rid}: NOT FOUND in registry")
            continue
        has = has_publish_endpoint(found[0])
        publish_found |= has
        print(f"  registered node {rid}: BLOCK_NODE endpoint with PUBLISH {'present' if has else 'MISSING'}")
    if not publish_found:
        print("  WARNING: no associated block node advertises PUBLISH; block node reward will not be paid.")
        ok = False

    print("  Reminder: the node must also be 'active' for the period (judges in enough rounds).")
    return ok
