"""Build the fully static, client-side interactive dashboard (PRD 5.9 v2).

No server process at all. A single self-contained HTML file embeds whatever
data is already known (the local cache, across every node it has) plus a
small JS app that can instantly re-slice that embedded data, or - for a
node/range not already known - fetch and classify live, directly from the
browser.

This works because the public mirror node sends
`Access-Control-Allow-Origin: *` (confirmed live against mainnet), so a
file:// page calling it directly hits no CORS wall. The earlier `--serve`
design's problem - an AI agent's sandbox printing a URL the operator's real
browser can't reach - does not apply here, since there is no process to
start at all; it's just a file, exactly like the plain one-shot reports.

DASHBOARD_JS's classify() is a deliberate line-for-line port of
classify.py's algorithm, used for the live-fetch path only (classifying
mirror node data the browser just fetched that isn't in the embedded
dataset). Keep the two in sync by hand - there is no automated cross-
language test for this (the project has no JS runtime dependency, by
design; see CLAUDE.md), so a change to classify.py's rules must be mirrored
here manually and verified in an actual browser.

Scope deliberately cut from the CLI for this first version, to keep the JS
port small: only "paid" basis (no --basis earned), no --split-rewards, no
CSV export. All still available via the CLI/--serve for anyone who needs
them.
"""
import json
from datetime import datetime, timezone

from . import cache as cache_mod
from .classify import CATEGORY, FEE_COLLECTION, NODE_REWARDS, STREAM_LABELS
from .html_report import (
    CATEGORY_HELP_HTML,
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    DISCLAIMER,
    STYLE,
    THEME_RESTORE_JS,
    THEME_TOGGLE_JS,
    _e,
)


def gather_embedded_rows(cache_path=None):
    """Every (node, date, stream) row already in the local cache, as a flat list."""
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    rows = cache_mod.load_all(cache_path)
    return [[node, day.isoformat(), stream, tb, cnt] for (node, day, stream), (tb, cnt) in sorted(rows.items())]


def render_dashboard(rows, cutover_ts, mirror_url, node_directory):
    """node_directory: every active node, as [{"account", "node_id", "company"}, ...]
    (nodes.node_directory()) - re-fetched from the mirror node live each time the
    dashboard is generated, so the picker always reflects the current network,
    not a stale list from when the tool was first downloaded."""
    generated_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "rows": rows,
        "cutoverTs": cutover_ts,
        "mirrorUrl": mirror_url,
        "category": CATEGORY,
        "streamLabels": STREAM_LABELS,
        "categoryLabels": CATEGORY_LABELS,
        "categoryOrder": CATEGORY_ORDER,
        "feeCollection": FEE_COLLECTION,
        "nodeRewards": NODE_REWARDS,
        "nodeDirectory": node_directory,
        "generatedAt": generated_at,
    }
    data_json = json.dumps(payload).replace("</script>", "<\\/script>")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Dashboard - Hedera Node Revenue Explorer</title>
<style>{STYLE}{DASHBOARD_STYLE}</style>
<script>{THEME_RESTORE_JS}</script>
</head>
<body>
<div class="app-header">
<h1 class="brand">Hedera Node Revenue Explorer</h1>
<button class="theme-toggle" id="theme-toggle" type="button" aria-label="Toggle dark mode">Dark mode</button>
</div>
<script type="application/json" id="embedded-data">{data_json}</script>
{CATEGORY_HELP_HTML}
{DASHBOARD_BODY}
<div class="disclaimer">{_e(DISCLAIMER)}</div>
<script>{DASHBOARD_JS}</script>
<script>{THEME_TOGGLE_JS}</script>
</body>
</html>
"""


DASHBOARD_STYLE = """
#status { margin: 0.5rem 0; font-size: 0.9rem; color: var(--text-secondary); }
#status.error { color: var(--status-critical); font-weight: 600; }
"""

DASHBOARD_BODY = """
<div class="forms">
<fieldset>
<legend>Date range report</legend>
<p class="field-help">See a node's revenue broken down by source (fees, network reward, staking reward, etc.) over any date range.</p>
<label>Node account<br>
<select id="node-input">
<option value="">Select a node...</option>
</select>
</label>
<label>Start<br><input type="date" id="start-input"></label>
<label>End<br><input type="date" id="end-input"></label>
<button id="run-report-btn" type="button">Run report</button>
</fieldset>
<fieldset>
<legend>Single transaction lookup</legend>
<p class="field-help">Look up a single transaction to understand its role in Node revenue.</p>
<label>Transaction ID<br><input type="text" id="tx-input" placeholder="0.0.3-1700000000-123456789"></label>
<button id="run-tx-btn" type="button">Look up transaction</button>
</fieldset>
</div>
<div id="status"></div>
<div id="report-results"></div>
<div id="tx-results"></div>
"""

DASHBOARD_JS = r"""
(function () {
  const DATA = JSON.parse(document.getElementById("embedded-data").textContent);
  const TINYBARS_PER_HBAR = 100000000;

  function escapeHtml(s) {
    const d = document.createElement("div");
    d.textContent = String(s);
    return d.innerHTML;
  }
  function hbar(tinybars) {
    return (tinybars / TINYBARS_PER_HBAR).toLocaleString(undefined, { minimumFractionDigits: 8, maximumFractionDigits: 8 });
  }
  function setStatus(msg, isError) {
    const el = document.getElementById("status");
    el.textContent = msg || "";
    el.className = isError ? "error" : "";
  }
  function badge(category) {
    const label = DATA.categoryLabels[category] || category;
    const icon = category === "mixed_review" ? "&#9888; " : "";
    return '<span class="badge badge-' + escapeHtml(category) + '">' + icon + escapeHtml(label) + '</span>';
  }
  function heroHtml(categoryTotals) {
    const total = (categoryTotals["fee_revenue"] || 0) + (categoryTotals["network_reward"] || 0);
    return '<div class="hero"><div class="hero-label">Total node income (fee revenue + network reward)</div>' +
      '<div class="hero-value">' + hbar(total) + ' HBAR</div></div>';
  }
  function statTilesHtml(categoryTotals) {
    const tiles = DATA.categoryOrder.filter(function (c) { return c in categoryTotals; }).map(function (cat) {
      return '<div class="stat-tile">' + badge(cat) + '<div class="stat-value">' + hbar(categoryTotals[cat]) + ' HBAR</div></div>';
    });
    return tiles.length ? '<div class="stat-tiles">' + tiles.join("") + '</div>' : "";
  }

  // One plain-language sentence per stream - mirrors html_report.py's
  // _STREAM_DESCRIPTIONS/_describe_credit. Keep the two in sync by hand.
  const STREAM_DESCRIPTIONS = {
    "node_fee_daily": "{account} received {amount} HBAR as part of the network's daily fee payout.",
    "node_fee_legacy": "{account} received {amount} HBAR as a direct transaction fee (legacy per-transaction fee system).",
    "query_payment_direct": "{account} received {amount} HBAR as a direct payment for answering a paid query.",
    "reward_0.0.801": "{account} received {amount} HBAR as its daily network reward (consensus node, and possibly block node, combined).",
    "reward_consensus_node": "{account} received {amount} HBAR as its consensus node reward.",
    "reward_block_node": "{account} received {amount} HBAR as its block node reward.",
    "fees_and_rewards_combined": "{account} received {amount} HBAR from a transaction that unusually combined a fee and a reward payout — flagged for manual review.",
    "staking_reward_0.0.800": "{account} received {amount} HBAR as a staking reward — not node operating income.",
    "other_credit": "{account} received {amount} HBAR from a credit that doesn't match any known fee or reward pattern.",
  };
  function describeCredit(account, stream, amount) {
    const template = STREAM_DESCRIPTIONS[stream] || "{account} received {amount} HBAR.";
    return escapeHtml(template.replace("{account}", account).replace("{amount}", hbar(amount)));
  }
  function whatThisMeansHtml(results) {
    const lines = [];
    for (const [account, parts] of results) {
      for (const [stream, amount] of parts) lines.push("<li>" + describeCredit(account, stream, amount) + "</li>");
    }
    return lines.length ? "<h2>What this means</h2>\n<ul>" + lines.join("") + "</ul>" : "";
  }

  // --- embedded data indexing ---
  const byNode = {};
  let minDate = {}, maxDate = {};
  for (const [node, date, stream, tinybars, count] of DATA.rows) {
    if (!byNode[node]) byNode[node] = [];
    byNode[node].push([date, stream, tinybars, count]);
    if (!minDate[node] || date < minDate[node]) minDate[node] = date;
    if (!maxDate[node] || date > maxDate[node]) maxDate[node] = date;
  }
  // Every active node on the network (account, node #, operator/company name),
  // fetched live from the mirror node when this dashboard was generated - not
  // limited to nodes we happen to already have income data for.
  const nodeAccounts = DATA.nodeDirectory.map(function (d) { return d.account; });
  const nodeSelect = document.getElementById("node-input");
  DATA.nodeDirectory.forEach(function (d) {
    const opt = document.createElement("option");
    opt.value = d.account;
    let label = d.account;
    if (d.node_id !== null && d.node_id !== undefined) label += " — Node " + d.node_id;
    if (d.company) label += " — " + d.company;
    opt.textContent = label;
    nodeSelect.appendChild(opt);
  });

  function todayUtc() {
    const d = new Date();
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  }
  function isoDate(d) { return d.toISOString().slice(0, 10); }
  function addDays(d, n) { return new Date(d.getTime() + n * 86400000); }
  function subtractMonths(d, n) {
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - n, d.getUTCDate()));
  }

  const endDefault = todayUtc();
  const startDefault = subtractMonths(endDefault, 2);
  document.getElementById("start-input").value = isoDate(startDefault);
  document.getElementById("end-input").value = isoDate(endDefault);

  // --- classify.py, ported line-for-line (see module docstring) ---
  function tsKey(ts) {
    const parts = String(ts).split(".");
    return [parseInt(parts[0], 10), parseInt(parts[1] || "0", 10)];
  }
  function tsBefore(a, b) {
    const [as_, an] = tsKey(a), [bs, bn] = tsKey(b);
    return as_ !== bs ? as_ < bs : an < bn;
  }
  function tsDateStr(ts) {
    const [sec] = tsKey(ts);
    return new Date(sec * 1000).toISOString().slice(0, 10);
  }
  function netTransfers(tx) {
    const net = {};
    for (const t of (tx.transfers || [])) net[t.account] = (net[t.account] || 0) + t.amount;
    return net;
  }
  function stakingRewardTo(tx, account) {
    return (tx.staking_reward_transfers || [])
      .filter(function (t) { return t.account === account; })
      .reduce(function (s, t) { return s + t.amount; }, 0);
  }
  function classify(tx, nodeAccount, cutoverTs) {
    const net = netTransfers(tx);
    const total = net[nodeAccount] || 0;
    if (total <= 0) return [];

    const parts = [];
    const stake = Math.min(stakingRewardTo(tx, nodeAccount), total);
    if (stake > 0) parts.push(["staking_reward_0.0.800", stake]);
    const amount = total - Math.max(stake, 0);
    if (amount <= 0) return parts;

    const fromFees = (net[DATA.feeCollection] || 0) < 0;
    const fromRewards = (net[DATA.nodeRewards] || 0) < 0;
    let stream;
    if (fromFees && fromRewards) {
      stream = "fees_and_rewards_combined";
    } else if (fromFees) {
      stream = "node_fee_daily";
    } else if (fromRewards) {
      stream = "reward_0.0.801";
    } else {
      const submittedHere = tx.node === nodeAccount;
      const beforeCutover = DATA.cutoverTs == null || tsBefore(tx.consensus_timestamp, DATA.cutoverTs);
      if (submittedHere && beforeCutover) {
        stream = "node_fee_legacy";
      } else if (submittedHere && tx.name === "CRYPTOTRANSFER") {
        stream = "query_payment_direct";
      } else {
        stream = "other_credit";
      }
    }
    parts.push([stream, amount]);
    return parts;
  }

  // --- mirror node access (direct browser fetch; CORS confirmed open) ---
  async function apiGet(url) {
    const full = url.startsWith("http") ? url : DATA.mirrorUrl + url;
    const resp = await fetch(full);
    if (!resp.ok) throw new Error("Mirror node error " + resp.status + " for " + full);
    return resp.json();
  }
  function buildQuery(paramsList) {
    const usp = new URLSearchParams();
    for (const [k, v] of paramsList) usp.append(k, v);
    return usp.toString();
  }
  function dateToEpoch(dateStr) {
    return Math.floor(Date.parse(dateStr + "T00:00:00Z") / 1000);
  }

  async function liveFetchRange(nodeAccount, start, end, onProgress) {
    const params = [
      ["account.id", nodeAccount],
      ["type", "credit"],
      ["timestamp", "gte:" + dateToEpoch(start)],
      ["timestamp", "lt:" + dateToEpoch(end)],
      ["order", "asc"],
      ["limit", "100"],
    ];
    let url = "/api/v1/transactions?" + buildQuery(params);
    const totals = {};
    let pages = 0, txCount = 0;
    while (url) {
      const data = await apiGet(url);
      pages++;
      for (const tx of (data.transactions || [])) {
        txCount++;
        for (const [stream, amount] of classify(tx, nodeAccount, DATA.cutoverTs)) {
          const day = tsDateStr(tx.consensus_timestamp);
          const key = day + "|" + stream;
          if (!totals[key]) totals[key] = [0, 0];
          totals[key][0] += amount;
          totals[key][1] += 1;
        }
      }
      onProgress(pages, txCount);
      url = (data.links && data.links.next) || null;
    }
    return totals;
  }

  function filterEmbedded(nodeAccount, start, end) {
    const totals = {};
    for (const [date, stream, tinybars, count] of (byNode[nodeAccount] || [])) {
      if (date < start || date >= end) continue;
      const key = date + "|" + stream;
      if (!totals[key]) totals[key] = [0, 0];
      totals[key][0] += tinybars;
      totals[key][1] += count;
    }
    return totals;
  }

  function isFullyEmbedded(nodeAccount, start, end) {
    if (!byNode[nodeAccount]) return false;
    return start >= minDate[nodeAccount] && end <= addDaysStr(maxDate[nodeAccount], 1);
  }
  function addDaysStr(dateStr, n) {
    return isoDate(addDays(new Date(dateStr + "T00:00:00Z"), n));
  }

  function renderReport(nodeAccount, start, end, totals, source) {
    const categoryTotals = {};
    for (const key of Object.keys(totals)) {
      const stream = key.split("|")[1];
      const cat = DATA.category[stream] || stream;
      categoryTotals[cat] = (categoryTotals[cat] || 0) + totals[key][0];
    }

    const detailKeys = Object.keys(totals).sort();
    const detailRows = detailKeys.map(function (key) {
      const [date, stream] = key.split("|");
      const [tb, count] = totals[key];
      const cat = DATA.category[stream] || stream;
      const label = DATA.streamLabels[stream] || stream;
      return '<tr><td>' + escapeHtml(date) + '</td>' +
        '<td>' + escapeHtml(label) + '</td>' +
        '<td>' + badge(cat) + '</td>' +
        '<td class="num">' + hbar(tb) + ' HBAR</td>' +
        '<td class="num">' + count + '</td></tr>';
    }).join("");

    document.getElementById("report-results").innerHTML =
      '<div class="meta">Node account <strong>' + escapeHtml(nodeAccount) + '</strong> &middot; ' +
      escapeHtml(start) + ' to ' + escapeHtml(end) + ' (UTC, end exclusive) &middot; source: ' + source + '</div>' +
      '<h2>Summary by category</h2>' + heroHtml(categoryTotals) + statTilesHtml(categoryTotals) +
      '<h2>Daily detail</h2><table><tr><th>Date (UTC)</th><th>Stream</th><th>Category</th><th>Total</th><th>Transactions</th></tr>' +
      detailRows + '</table>';
  }

  document.getElementById("run-report-btn").addEventListener("click", async function () {
    const nodeAccount = document.getElementById("node-input").value.trim();
    const start = document.getElementById("start-input").value;
    const end = document.getElementById("end-input").value;
    document.getElementById("report-results").innerHTML = "";
    document.getElementById("tx-results").innerHTML = ""; // only one result panel showing at a time
    if (!nodeAccount) { setStatus("Enter a node account, e.g. 0.0.3", true); return; }
    if (!start || !end) { setStatus("Enter both a start and end date.", true); return; }

    if (isFullyEmbedded(nodeAccount, start, end)) {
      setStatus("Using already-known data (instant, no network).");
      renderReport(nodeAccount, start, end, filterEmbedded(nodeAccount, start, end), "embedded data");
      setStatus("");
      return;
    }

    try {
      setStatus("Fetching live from the mirror node (0 pages, 0 transactions so far)...");
      const totals = await liveFetchRange(nodeAccount, start, end, function (pages, txCount) {
        setStatus("Fetching live from the mirror node (" + pages + " page(s), " + txCount + " transaction(s) so far)...");
      });
      setStatus("Done.");
      renderReport(nodeAccount, start, end, totals, "live mirror node fetch");
    } catch (err) {
      setStatus("Could not reach the mirror node: " + err.message, true);
    }
  });

  document.getElementById("run-tx-btn").addEventListener("click", async function () {
    const rawTxId = document.getElementById("tx-input").value.trim();
    document.getElementById("tx-results").innerHTML = "";
    document.getElementById("report-results").innerHTML = ""; // only one result panel showing at a time
    if (!rawTxId) { setStatus("Enter a transaction ID.", true); return; }
    const m = rawTxId.match(/^(\d+\.\d+\.\d+)@(\d+)\.(\d+)$/);
    const txId = m ? (m[1] + "-" + m[2] + "-" + m[3]) : rawTxId;

    try {
      setStatus("Looking up transaction...");
      const data = await apiGet("/api/v1/transactions/" + txId);
      const txs = data.transactions || [];
      if (!txs.length) {
        setStatus("");
        document.getElementById("tx-results").innerHTML = '<div class="not-related">Transaction not found</div>';
        return;
      }
      const tx = txs[0];
      const accounts = Array.from(new Set((tx.transfers || []).map(function (t) { return t.account; })))
        .filter(function (a) { return nodeAccounts.indexOf(a) !== -1; })
        .sort();

      const results = [];
      for (const account of accounts) {
        const parts = classify(tx, account, DATA.cutoverTs);
        if (parts.length) results.push([account, parts]);
      }

      setStatus("");
      if (!results.length) {
        document.getElementById("tx-results").innerHTML = '<div class="not-related">Transaction not related to Node Revenue</div>';
        return;
      }
      const rows = [];
      for (const [account, parts] of results) {
        for (const [stream, amount] of parts) {
          const cat = DATA.category[stream] || stream;
          const label = DATA.streamLabels[stream] || stream;
          rows.push('<tr><td>' + escapeHtml(account) + '</td>' +
            '<td>' + escapeHtml(label) + '</td>' +
            '<td>' + badge(cat) + '</td>' +
            '<td class="num">' + hbar(amount) + ' HBAR</td></tr>');
        }
      }
      document.getElementById("tx-results").innerHTML =
        '<div class="meta">Transaction <strong>' + escapeHtml(txId) + '</strong> &middot; consensus time ' +
        escapeHtml(tx.consensus_timestamp) + '</div>' +
        '<h2>Node revenue in this transaction</h2><table><tr><th>Node account</th><th>Stream</th><th>Category</th><th>Amount</th></tr>' +
        rows.join("") + '</table>' +
        whatThisMeansHtml(results);
    } catch (err) {
      setStatus("Could not reach the mirror node: " + err.message, true);
    }
  });
})();
"""
