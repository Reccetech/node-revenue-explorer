"""Build the fully static, client-side interactive dashboard (PRD 5.9 v2).

No server process at all. A single self-contained HTML file embeds whatever
data is already known (the local cache, across every node it has, plus the
exact date ranges that cache has actually checked) and a small JS app that
re-slices that embedded data instantly, or - for anything not already known
- fetches and classifies live, directly from the browser.

This works because the public mirror node sends
`Access-Control-Allow-Origin: *` (confirmed live against mainnet), so a
file:// page calling it directly hits no CORS wall. The earlier `--serve`
design's problem - an AI agent's sandbox printing a URL the operator's real
browser can't reach - does not apply here, since there is no process to
start at all; it's just a file, exactly like the plain one-shot reports.

Live fetch strategy (why it's fast):

1. Payouts first. The daily fee payout (debit from 0.0.802) and the daily
   network reward (debit from 0.0.801) are each ONE network-wide transaction
   per day that credits every eligible node at once (verified live: each
   0.0.801 debit credits ~16 node accounts, each 0.0.802 debit ~30). Scanning
   the payer side gives every node's payouts for a whole year in a handful
   of pages, so the headline numbers show within seconds. They're kept
   in-page per day and reused when switching nodes.
2. Full scan in parallel. The authoritative result still comes from walking
   every credit to the node account (busy nodes get ~650-950 direct query
   payment credits/day: ~99% of pages but ~0.1% of HBAR). The range is cut
   into day-aligned windows fetched concurrently (the mirror node serves
   HTTP/2, so the browser's 6-connections-per-host HTTP/1.1 cap doesn't
   apply). Each day switches from "payouts only" to "fully scanned" as soon
   as all its windows finish, and payer-side vs node-side payout totals are
   cross-checked per day - any disagreement is flagged, not hidden.

DASHBOARD_JS's classify() is a deliberate line-for-line port of
classify.py's algorithm. Keep the two in sync by hand - there is no
automated cross-language test for this (the project has no JS runtime
dependency, by design; see CLAUDE.md), so a change to classify.py's rules
must be mirrored here manually and verified in an actual browser.

The dashboard also offers a "Daily ledger (gross)" view alongside the
classified breakdown (a toggle, not a replacement - see CLAUDE.md on why
these two deliberately coexist here but not in the CLI/HTML/CSV output).
Its debit scan, historical exchange-rate lookup, and historical balance
lookup are hand-ported from income.py's outgoing_by_day and mirror.py's
exchange_rate_at/balance_at respectively - keep those three in sync by hand
too, the same way classify() is kept in sync with classify.py.

Scope deliberately cut from the CLI for this version, to keep the JS port
small: only "paid" basis (no --basis earned) and no --split-rewards. Both
are still available via the CLI.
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


def gather_coverage(cache_path=None):
    """{node: [[start, end], ...]} - the date ranges the local cache has actually
    checked, per node. The dashboard must test requests against these, not
    against the min/max dates of rows it happens to have: a day with no rows
    inside a covered range is a real zero; a day outside one is unknown."""
    cache_path = cache_path if cache_path is not None else cache_mod.DEFAULT_CACHE_PATH
    return {
        node: [[s.isoformat(), e.isoformat()] for s, e in ranges]
        for node, ranges in cache_mod.all_covered_ranges(cache_path).items()
    }


def render_dashboard(rows, cutover_ts, mirror_url, node_directory, coverage=None, exchange_rate=None,
                     defaults=None):
    """node_directory: every active node, as [{"account", "node_id", "company"}, ...]
    (nodes.node_directory()) - re-fetched from the mirror node live each time the
    dashboard is generated, so the picker always reflects the current network.

    coverage: gather_coverage() output. Without it, embedded rows are never
    trusted as complete (everything is fetched live) - safer than guessing.
    exchange_rate: raw /api/v1/network/exchangerate JSON fetched at generation
    time, used only as a fallback if the page can't fetch a live one.
    defaults: optional {"node", "start", "through"} to pre-fill (and, if a node
    is given, immediately run) the date-range form.
    """
    generated_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "rows": rows,
        "coverage": coverage or {},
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
        "exchangeRate": exchange_rate,
        "defaults": defaults or {},
    }
    # Escape every "<" (not just "</"): operator-supplied node descriptions are
    # free text, and e.g. "<!--<script>" inside a script element would put the
    # HTML parser into an escaped state and swallow the rest of the page.
    data_json = json.dumps(payload).replace("<", "\\u003c")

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
{DASHBOARD_BODY}
{CATEGORY_HELP_HTML}
<div class="disclaimer">{_e(DISCLAIMER)}</div>
<script>{DASHBOARD_JS}</script>
<script>{THEME_TOGGLE_JS}</script>
</body>
</html>
"""


DASHBOARD_STYLE = """
#status { margin: 0.5rem 0; font-size: 0.9rem; color: var(--text-secondary); min-height: 1.2em; }
#status.error { color: var(--status-critical); font-weight: 600; }
.presets { display: flex; flex-wrap: wrap; gap: 0.35rem; margin: 0.4rem 0 0.2rem; }
fieldset .presets button, button.secondary {
  margin-top: 0; padding: 0.25rem 0.7rem; font-size: 0.8rem; font-weight: 500; cursor: pointer; border-radius: 999px;
  background: var(--surface-page); color: var(--text-primary); border: 1px solid var(--border);
}
button.primary {
  padding: 0.45rem 1.1rem; cursor: pointer; border: none; border-radius: 999px;
  background: var(--cat-fee); color: #ffffff; font-weight: 600; font-size: 0.9rem;
}
button.primary:hover { filter: brightness(1.08); }
.progress-panel { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px;
  padding: 0.75rem 1rem; margin: 0.75rem 0 1rem; font-size: 0.88rem; }
.progress-panel progress { width: 100%; height: 0.6rem; margin: 0.45rem 0 0.2rem; accent-color: var(--cat-fee); }
.progress-row { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
.muted { color: var(--text-secondary); }
.hero .hero-usd { font-size: 1.15rem; font-weight: 500; color: var(--text-primary); margin-top: 0.1rem; }
.rate-note { font-size: 0.8rem; color: var(--text-secondary); margin-top: 0.25rem; max-width: 52rem; }
.toolbar { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; margin: 0.5rem 0; font-size: 0.85rem; }
.toolbar select { padding: 0.2rem 0.4rem; border: 1px solid var(--border); border-radius: 6px;
  background: var(--surface-page); color: var(--text-primary); font: inherit; }
tr.prelim td { color: var(--text-secondary); font-style: italic; }
table.breakdown { width: auto; }
table.breakdown th, table.breakdown td { white-space: nowrap; }
table.breakdown th.num, table.breakdown td.num { padding-left: 2rem; }
tr.total-row td { font-weight: 600; background: var(--surface-page); }
details.raw-detail { margin-top: 1rem; }
details.raw-detail summary { cursor: pointer; font-weight: 600; font-size: 0.9rem; }
.ok-note { color: var(--cat-staking); font-weight: 600; }
"""

DASHBOARD_BODY = """
<div class="forms">
<fieldset>
<legend>Date range report</legend>
<p class="field-help">See a node's revenue broken down by source (fees, network reward, staking reward, etc.) over any date range. Daily payouts and rewards appear within seconds; direct query payments fill in as they're scanned.</p>
<label>Node account<br>
<select id="node-input">
<option value="">Select a node...</option>
</select>
</label>
<label>View<br>
<select id="view-mode">
<option value="classified">Classified breakdown</option>
<option value="ledger">Daily ledger (gross)</option>
</select>
</label>
<div class="presets" id="presets">
<button type="button" data-days="7">Last 7 days</button>
<button type="button" data-days="30">Last 30 days</button>
<button type="button" data-days="90">Last 90 days</button>
<button type="button" data-preset="ytd">Year to date</button>
<button type="button" data-days="365">Last 365 days</button>
</div>
<label>Start (UTC)<br><input type="date" id="start-input"></label>
<label>Through (UTC, inclusive)<br><input type="date" id="end-input"></label>
<button id="run-report-btn" type="button">Run report</button>
</fieldset>
<fieldset>
<legend>Single transaction lookup</legend>
<p class="field-help">Look up a single transaction to understand its role in Node revenue. Accepts 0.0.X-seconds-nanos, 0.0.X@seconds.nanos, or a HashScan transaction link.</p>
<label>Transaction ID<br><input type="text" id="tx-input" placeholder="0.0.3-1700000000-123456789" size="34"></label>
<button id="run-tx-btn" type="button">Look up transaction</button>
</fieldset>
</div>
<div id="status" role="status" aria-live="polite"></div>
<div id="report-results"></div>
<div id="tx-results"></div>
"""

DASHBOARD_JS = r"""
(function () {
  "use strict";
  const DATA = JSON.parse(document.getElementById("embedded-data").textContent);
  const TINYBARS_PER_HBAR = 100000000;
  const CONCURRENCY = 20;          // mirror node is HTTP/2; see module docstring
  const PAYOUT_CONCURRENCY = 6;
  const PAYOUT_SPAN_DAYS = 31;
  const MAX_ATTEMPTS = 6;
  const PAYOUT_STREAMS = { "node_fee_daily": 1, "reward_0.0.801": 1, "fees_and_rewards_combined": 1 };
  const $ = function (id) { return document.getElementById(id); };

  // ---------- formatting ----------
  function escapeHtml(s) {
    const d = document.createElement("div");
    d.textContent = String(s);
    return d.innerHTML;
  }
  function hbarFull(tb) {
    return (tb / TINYBARS_PER_HBAR).toLocaleString("en-US", { minimumFractionDigits: 8, maximumFractionDigits: 8 });
  }
  function hbarShort(tb) {
    const v = tb / TINYBARS_PER_HBAR;
    if (v !== 0 && Math.abs(v) < 0.01) return "<0.01";
    return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function hbarHtml(tb) {
    return '<span title="' + hbarFull(tb) + ' HBAR">' + escapeHtml(hbarShort(tb)) + '</span>';
  }
  const USD_FMT = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  function usdText(tb) {
    if (!rate) return "";
    const v = (tb / TINYBARS_PER_HBAR) * rate.usdPerHbar;
    if (v !== 0 && Math.abs(v) < 0.01) return "<$0.01";
    return USD_FMT.format(v);
  }
  function fmtTimeUtc(d) {
    return d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
  }
  function fmtDuration(sec) {
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return sec + "s";
    const m = Math.floor(sec / 60), s = sec % 60;
    if (m < 60) return m + "m " + String(s).padStart(2, "0") + "s";
    return Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m";
  }
  function setStatus(msg, isError) {
    const el = $("status");
    el.textContent = msg || "";
    el.className = isError ? "error" : "";
  }
  function badge(category) {
    const label = DATA.categoryLabels[category] || category;
    const icon = category === "mixed_review" ? "&#9888; " : "";
    return '<span class="badge badge-' + escapeHtml(category) + '">' + icon + escapeHtml(label) + '</span>';
  }

  // ---------- dates (all UTC, YYYY-MM-DD strings) ----------
  function isoDate(d) { return d.toISOString().slice(0, 10); }
  function parseDay(s) { return new Date(s + "T00:00:00Z"); }
  function addDaysStr(s, n) { return isoDate(new Date(parseDay(s).getTime() + n * 86400000)); }
  function todayStr() { return isoDate(new Date()); }
  function dateToEpoch(s) { return Math.floor(parseDay(s).getTime() / 1000); }
  function daysBetween(start, end) {
    const out = [];
    for (let d = start; d < end; d = addDaysStr(d, 1)) out.push(d);
    return out;
  }
  // A UTC day is "settled" (safe to remember in-page) if it had ended more
  // than 15 minutes before the run STARTED - the mirror node can lag
  // consensus, and a run that began before midnight may have read the end of
  // that day before it happened. Always pass the run's start time.
  function isSettledDay(day, asOfMs) {
    return dateToEpoch(addDaysStr(day, 1)) + 15 * 60 <= asOfMs / 1000;
  }

  // ---------- classify.py, ported line-for-line (see module docstring) ----------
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
      const beforeCutover = cutoverTs == null || tsBefore(tx.consensus_timestamp, cutoverTs);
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
  function addTo(totals, stream, amount) {
    if (!totals[stream]) totals[stream] = [0, 0];
    totals[stream][0] += amount;
    totals[stream][1] += 1;
  }

  // ---------- mirror node access: retry/backoff, cancellable ----------
  function abortError() { const e = new Error("Stopped"); e.name = "AbortError"; return e; }
  function sleep(ms, signal) {
    return new Promise(function (resolve, reject) {
      if (signal && signal.aborted) { reject(abortError()); return; }
      const t = setTimeout(resolve, ms);
      if (signal) signal.addEventListener("abort", function () { clearTimeout(t); reject(abortError()); }, { once: true });
    });
  }
  let retryCount = 0;
  async function apiGet(url, signal) {
    const full = url.startsWith("http") ? url : DATA.mirrorUrl + url;
    let lastErr = null;
    for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
      if (attempt > 0) { retryCount++; await sleep(Math.min(1000 * Math.pow(2, attempt - 1), 30000), signal); }
      let resp;
      try {
        resp = await fetch(full, { signal: signal });
      } catch (err) {
        if (err.name === "AbortError") throw err;
        lastErr = err;  // network failure: back off and retry, same as mirror.py
        continue;
      }
      if (resp.ok) {
        try {
          return await resp.json();
        } catch (err) {
          if (err.name === "AbortError") throw err;
          lastErr = err;  // stream reset / truncated body mid-read: retry like any network failure
          continue;
        }
      }
      if ([429, 500, 502, 503, 504].indexOf(resp.status) !== -1) { lastErr = new Error("HTTP " + resp.status); continue; }
      const e = new Error("Mirror node error " + resp.status + " for " + full);
      e.status = resp.status;
      throw e;
    }
    throw new Error("Mirror node unreachable after " + MAX_ATTEMPTS + " attempts (" + (lastErr ? lastErr.message : "unknown") + ")");
  }
  function buildQuery(paramsList) {
    const usp = new URLSearchParams();
    for (const [k, v] of paramsList) usp.append(k, v);
    return usp.toString();
  }
  // Follow links.next from a first URL. A cursor is inherently sequential;
  // parallelism comes from running many independent windows at once.
  async function paginate(url, signal, onPage) {
    while (url) {
      const data = await apiGet(url, signal);
      onPage(data);
      url = (data.links && data.links.next) || null;
    }
  }
  // A work queue that items can be added to while it runs (heavy windows
  // split themselves). One failure aborts everything still in flight.
  function runQueue(initial, concurrency, controller, worker) {
    return new Promise(function (resolve, reject) {
      const queue = initial.slice();
      let active = 0, settled = false;
      function fail(err) { if (!settled) { settled = true; controller.abort(); reject(err); } }
      function push(item) { queue.push(item); pump(); }
      function pump() {
        if (settled) return;
        if (controller.signal.aborted) { fail(abortError()); return; }
        while (active < concurrency && queue.length) {
          const item = queue.shift();
          active++;
          worker(item, push).then(function () { active--; pump(); }, fail);
        }
        if (!queue.length && !active) { settled = true; resolve(); }
      }
      pump();
    });
  }

  // ---------- USD conversion: Hedera's on-chain exchange rate ----------
  // Same host as everything else (no new third party). The network sets the
  // HBAR amount of the daily node reward from this rate, so it's the natural
  // basis for an informational conversion. Not a price quote or valuation.
  let rate = null;  // {usdPerHbar, asOf: Date, live: bool}
  function rateFromJson(json, nowSec) {
    if (!json || !json.current_rate) return null;
    let r = json.current_rate;
    if (json.next_rate && r.expiration_time && nowSec >= r.expiration_time) r = json.next_rate;
    if (!r.hbar_equivalent) return null;
    return r.cent_equivalent / r.hbar_equivalent / 100;
  }
  (function initRate() {
    const fallback = rateFromJson(DATA.exchangeRate, Date.parse(DATA.generatedAt) / 1000);
    if (fallback) rate = { usdPerHbar: fallback, asOf: new Date(DATA.generatedAt), live: false };
    apiGet("/api/v1/network/exchangerate").then(function (json) {
      const live = rateFromJson(json, Date.now() / 1000);
      if (live) { rate = { usdPerHbar: live, asOf: new Date(), live: true }; rerender(); }
    }).catch(function () { /* keep the fallback; HBAR figures never depend on this */ });
  })();
  function rateNoteHtml() {
    if (!rate) return '<div class="rate-note">USD conversion unavailable (could not fetch the network exchange rate).</div>';
    const when = rate.live ? "as of " + fmtTimeUtc(rate.asOf)
      : "from when this dashboard was generated, " + fmtTimeUtc(rate.asOf) + " (live rate unavailable)";
    return '<div class="rate-note">USD at Hedera’s on-chain HBAR/USD exchange rate: $' +
      rate.usdPerHbar.toFixed(5) + ' per HBAR, ' + escapeHtml(when) +
      '. An informational conversion at the current rate, not the value on the day received, a price quote, or a valuation.</div>';
  }

  // ---------- node directory / picker ----------
  const nodeInfo = {};
  DATA.nodeDirectory.forEach(function (d) { nodeInfo[d.account] = d; });
  function nodeLabel(account) {
    const d = nodeInfo[account];
    let label = account;
    if (d && d.node_id !== null && d.node_id !== undefined) label += " — Node " + d.node_id;
    if (d && d.company) label += " — " + d.company;
    return label;
  }
  function acctNum(a) { return a.split(".").map(function (x) { return parseInt(x, 10); }); }
  function cmpAccount(a, b) {
    const x = acctNum(a), y = acctNum(b);
    for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] - y[i];
    return 0;
  }
  const nodeSelect = $("node-input");
  DATA.nodeDirectory.forEach(function (d) {
    const opt = document.createElement("option");
    opt.value = d.account;
    opt.textContent = nodeLabel(d.account);
    nodeSelect.appendChild(opt);
  });

  // ---------- embedded data (local cache), coverage-aware ----------
  const embedded = {};  // node -> day -> {stream: [tb, cnt]}
  for (const [node, day, stream, tb, cnt] of DATA.rows) {
    if (!embedded[node]) embedded[node] = {};
    if (!embedded[node][day]) embedded[node][day] = {};
    embedded[node][day][stream] = [tb, cnt];
  }
  function embeddedCovers(node, day) {
    for (const [s, e] of (DATA.coverage[node] || [])) if (s <= day && day < e) return true;
    return false;
  }

  // ---------- in-page memory (this tab only; nothing persisted to disk) ----------
  const scannedMemo = {};   // node|day -> {stream: [tb, cnt]} for settled, fully scanned days
  const payoutMemo = {};    // day -> [payout txs] for settled days (shared by every node)

  // ---------- form defaults, presets, remembered selection ----------
  const LAST_KEY = "nre-dashboard-last";
  function setRange(start, through) { $("start-input").value = start; $("end-input").value = through; }
  function presetRange(btn) {
    const through = addDaysStr(todayStr(), -1);  // last complete UTC day
    if (btn.dataset.preset === "ytd") return [through.slice(0, 4) + "-01-01", through];
    return [addDaysStr(through, -(parseInt(btn.dataset.days, 10) - 1)), through];
  }
  function readHash() {
    const out = {};
    new URLSearchParams(location.hash.replace(/^#/, "")).forEach(function (v, k) { out[k] = v; });
    return out;
  }
  let remembered = {};
  try { remembered = JSON.parse(localStorage.getItem(LAST_KEY) || "{}"); } catch (e) { remembered = {}; }
  const fromCli = DATA.defaults || {};
  const fromHash = readHash();
  const pick = function (k) { return fromHash[k] || fromCli[k] || remembered[k] || ""; };
  setRange(addDaysStr(todayStr(), -30), addDaysStr(todayStr(), -1));
  if (pick("start") && pick("through")) setRange(pick("start"), pick("through"));
  if (pick("node") && nodeInfo[pick("node")]) nodeSelect.value = pick("node");
  const autoRun = !!((fromHash.node || fromCli.node) && nodeSelect.value);

  $("presets").addEventListener("click", function (ev) {
    const btn = ev.target.closest("button");
    if (!btn) return;
    const range = presetRange(btn);
    setRange(range[0], range[1]);
    if (nodeSelect.value) runReport();
  });
  nodeSelect.addEventListener("change", function () { if (nodeSelect.value) runReport(); });
  $("view-mode").addEventListener("change", function () {
    viewMode = $("view-mode").value;
    if (current) { if (viewMode === "ledger") ensureLedgerData(current); rerender(); }
  });

  // ---------- the report run ----------
  let current = null;
  let lastRender = 0;
  let renderPending = false;

  function scheduleRender() {
    if (renderPending) return;
    renderPending = true;
    const wait = Math.max(0, 400 - (performance.now() - lastRender));
    setTimeout(function () { renderPending = false; lastRender = performance.now(); rerender(); }, wait);
  }
  function rerender() {
    if (current) renderReport(current);
  }

  function chooseWindowHours(dayCount) {
    // Enough windows to keep every lane busy (and balanced at the tail), but
    // never letting a window cross a UTC day boundary.
    const options = [24, 12, 8, 6, 4, 3, 2, 1];
    for (const h of options) if (dayCount * (24 / h) >= CONCURRENCY * 3) return h;
    return 1;
  }
  function contiguousSpans(days, maxLen) {
    const spans = [];
    let cur = null;
    for (const d of days) {
      if (cur && cur.end === d && cur.len < maxLen) { cur.end = addDaysStr(d, 1); cur.len++; }
      else { cur = { start: d, end: addDaysStr(d, 1), len: 1 }; spans.push(cur); }
    }
    return spans;
  }

  async function runReport() {
    const node = nodeSelect.value.trim();
    const start = $("start-input").value;
    let through = $("end-input").value;
    $("tx-results").innerHTML = "";
    if (!node) { setStatus("Select a node account.", true); return; }
    if (!start || !through) { setStatus("Enter both a start and a through date.", true); return; }
    if (through < start) { setStatus("The through date is before the start date.", true); return; }
    if (start > todayStr()) { setStatus("That range is entirely in the future.", true); return; }
    const notes = [];
    if (through > todayStr()) { through = todayStr(); notes.push("Through date was in the future; clamped to today (UTC)."); }
    const end = addDaysStr(through, 1);
    if (through === todayStr()) notes.push("Includes today (UTC), which is still in progress - today's figures are partial.");

    if (current) current.controller.abort();
    const run = {
      controller: new AbortController(), previewController: new AbortController(), startedAt: Date.now(), node: node, start: start, through: through, end: end,
      days: daysBetween(start, end), notes: notes, t0: performance.now(),
      dayData: {},        // day -> {stream: [tb, cnt]} for fully known days (cache / memo / scan)
      daySource: {},      // day -> "cache" | "memo" | "scan"
      payoutTotals: {},   // day -> {stream: [tb, cnt]} from the payer-side payout scan
      payoutDays: {},     // day -> true once the payer side is known for that day
      payoutDone: false, scanDone: false, stopped: false, error: null, previewError: null, compared: 0,
      windows: [], scanStart: 0, payoutSecs: 0, payoutEligible: 0, txSeen: 0, pages: 0, mismatches: [],
      ledgerRequested: false, ledgerController: null, ledgerLoading: false, ledgerError: null,
      ratesRequested: false, ratesLoading: false, ratesError: null,
      outgoing: {}, rates: {}, balances: {},
    };
    current = run;
    retryCount = 0;
    try { localStorage.setItem(LAST_KEY, JSON.stringify({ node: node, start: start, through: through })); } catch (e) {}
    try { history.replaceState(null, "", "#" + buildQuery([["node", node], ["start", start], ["through", through]])); } catch (e) {}

    const needScan = [];
    for (const day of run.days) {
      if (embeddedCovers(node, day)) { run.dayData[day] = (embedded[node] || {})[day] || {}; run.daySource[day] = "cache"; }
      else if (scannedMemo[node + "|" + day]) { run.dayData[day] = scannedMemo[node + "|" + day]; run.daySource[day] = "memo"; }
      else needScan.push(day);
    }
    setStatus("");
    if (!needScan.length) { run.payoutDone = run.scanDone = true; renderReport(run); return; }
    renderReport(run);

    // The payer-side preview is optional: it gets its own controller, so its
    // failure is only a warning and never aborts (or holds up) the
    // authoritative full scan. Stop / a new run aborts both.
    run.controller.signal.addEventListener("abort", function () { run.previewController.abort(); }, { once: true });
    fetchPayouts(run, needScan).catch(function (err) {
      if (err.name !== "AbortError" && run === current) { run.previewError = err.message; scheduleRender(); }
    });
    const scanErr = await fullScan(run, needScan).then(function () { return null; }, function (err) { return err; });
    if (run !== current) return;
    if (scanErr) {
      if (scanErr.name === "AbortError") run.stopped = true;
      else run.error = scanErr.message;
    }
    // The scan is authoritative: abort a still-running preview and finish now,
    // cross-checking whatever payer-side days had already arrived.
    if (!run.payoutDone) run.previewController.abort();
    crossCheck(run);
    renderReport(run);
  }

  // Phase 1: payouts from the payer side, every node at once.
  //
  // After the regime B cutover, account 0.0.801 sees only ~3 transactions a
  // day (verified live over all 286 days since): the daily fee payout (which
  // debits 0.0.802 and credits 0.0.801 its network share), the daily reward
  // payout (which debits 0.0.801), and a 1-tinybar ping. So an UNFILTERED
  // 0.0.801 scan returns both payout transactions for every node in a page
  // or two per month. (Don't add type=debit, and don't scan 0.0.802: the
  // mirror node handles those filters pathologically slowly - a year of
  // 0.0.802 debits took 122s, 0.0.801 debits hit a 502.) Before the cutover
  // 0.0.801 was credited on every transaction, so days before the first full
  // payout day are left to the full scan.
  //
  // Staking rewards ride on whichever credit touches the account first after
  // the staking period ends - usually, but not always, the fee payout - so
  // they come from /accounts/<id>/rewards instead (matched the classifier
  // exactly in live checks).
  const PAYOUT_START = DATA.cutoverTs == null ? null : addDaysStr(tsDateStr(DATA.cutoverTs), 1);
  async function fetchPayouts(run, days) {
    const eligible = PAYOUT_START ? days.filter(function (d) { return d >= PAYOUT_START; }) : [];
    run.payoutEligible = eligible.length;
    if (!eligible.length) { run.payoutDone = true; return; }
    const missing = eligible.filter(function (d) { return !payoutMemo[d]; });
    const collected = {};
    const staking = {};
    for (const d of missing) collected[d] = new Map();
    const tasks = [];
    for (const span of contiguousSpans(missing, PAYOUT_SPAN_DAYS)) tasks.push({ kind: "payouts", span: span });
    for (const span of contiguousSpans(eligible, 90)) tasks.push({ kind: "staking", span: span });
    const signal = run.previewController.signal;
    await runQueue(tasks, PAYOUT_CONCURRENCY, run.previewController, async function (task) {
      const range = [["timestamp", "gte:" + dateToEpoch(task.span.start)], ["timestamp", "lt:" + dateToEpoch(task.span.end)],
        ["order", "asc"], ["limit", "100"]];
      if (task.kind === "payouts") {
        await paginate("/api/v1/transactions?" + buildQuery([["account.id", DATA.nodeRewards]].concat(range)), signal, function (data) {
          for (const tx of (data.transactions || [])) {
            const m = collected[tsDateStr(tx.consensus_timestamp)];
            if (m) m.set(tx.consensus_timestamp, tx);
          }
        });
      } else {
        await paginate("/api/v1/accounts/" + encodeURIComponent(run.node) + "/rewards?" + buildQuery(range), signal, function (data) {
          for (const r of (data.rewards || [])) {
            if (r.amount > 0) addTo(staking[tsDateStr(r.timestamp)] || (staking[tsDateStr(r.timestamp)] = {}), "staking_reward_0.0.800", r.amount);
          }
        });
      }
    });
    for (const d of missing) {
      const txs = Array.from(collected[d].values());
      if (isSettledDay(d, run.startedAt)) payoutMemo[d] = txs;
    }
    for (const d of eligible) {
      const totals = {};
      for (const tx of (payoutMemo[d] || Array.from((collected[d] || new Map()).values()))) {
        for (const [stream, amount] of classify(tx, run.node, DATA.cutoverTs)) {
          if (PAYOUT_STREAMS[stream]) addTo(totals, stream, amount);
        }
      }
      if (staking[d]) totals["staking_reward_0.0.800"] = staking[d]["staking_reward_0.0.800"];
      run.payoutTotals[d] = totals;
      run.payoutDays[d] = true;
    }
    run.payoutSecs = (performance.now() - run.t0) / 1000;
    run.payoutDone = true;
    scheduleRender();
  }

  // Phase 2: authoritative node-side scan of every credit, in parallel
  // windows. A window whose first page shows it's heavy (spike days can hit
  // 16,000+ credits) splits its remaining span into sub-windows that join
  // the queue, so one busy day never becomes one long sequential chain.
  function creditUrl(node, lo, hiSec) {
    return "/api/v1/transactions?" + buildQuery([["account.id", node], ["type", "credit"],
      ["timestamp", lo], ["timestamp", "lt:" + hiSec], ["order", "asc"], ["limit", "100"]]);
  }
  async function fullScan(run, days) {
    const hoursPost = chooseWindowHours(days.length);
    const windows = [];
    const pendingByDay = {};
    const partial = {};
    for (const day of days) {
      const base = dateToEpoch(day);
      // Pre-cutover days carry ~5,000-10,000 legacy-fee credits each: start small.
      const hours = (PAYOUT_START && day < PAYOUT_START) ? 1 : hoursPost;
      pendingByDay[day] = 24 / hours;
      partial[day] = {};
      for (let h = 0; h < 24; h += hours) windows.push({ day: day, loSec: base + h * 3600, lo: "gte:" + (base + h * 3600), hi: base + (h + hours) * 3600 });
    }
    for (const w of windows) { w.pos = w.loSec; w.txs = 0; w.done = false; }
    run.windows = windows.slice();
    run.scanStart = performance.now();
    const signal = run.controller.signal;
    await runQueue(windows, CONCURRENCY, run.controller, async function (w, push) {
      const totals = {};
      let pos = w.loSec;
      let url = creditUrl(run.node, w.lo, w.hi);
      let firstPage = true;
      while (url) {
        const data = await apiGet(url, signal);
        const txs = data.transactions || [];
        run.pages++;
        w.txs += txs.length;
        for (const tx of txs) {
          run.txSeen++;
          for (const [stream, amount] of classify(tx, run.node, DATA.cutoverTs)) addTo(totals, stream, amount);
        }
        let next = (data.links && data.links.next) || null;
        if (txs.length) {
          const lastTs = txs[txs.length - 1].consensus_timestamp;
          const lastSec = tsKey(lastTs)[0];
          if (next && firstPage) {
            const estPages = (w.hi - lastSec) / Math.max(lastSec - w.loSec, 1);
            const k = Math.min(Math.ceil(estPages / 3), 8);
            const step = Math.floor((w.hi - lastSec) / Math.max(k, 1));
            if (k > 1 && step >= 1) {
              // Keep (lastTs, lastSec+step) on this cursor; hand the rest out on
              // integer-second boundaries so no nanosecond precision is lost.
              const hint = w.txs / Math.max(lastSec - w.loSec, 1);
              for (let i = 1; i < k; i++) {
                const lo = lastSec + i * step;
                const sub = { day: w.day, loSec: lo, lo: "gte:" + lo, hi: i === k - 1 ? w.hi : lo + step, pos: lo, txs: 0, done: false, hint: hint };
                run.windows.push(sub);
                push(sub);
                pendingByDay[w.day]++;
              }
              w.hi = lastSec + step;
              next = creditUrl(run.node, "gt:" + lastTs, w.hi);
            }
          }
          const reached = Math.min(lastSec, w.hi);
          if (reached > pos) pos = reached;
          w.pos = pos;
        }
        firstPage = false;
        url = next;
        scheduleRender();
      }
      w.pos = w.hi;
      w.done = true;
      const acc = partial[w.day];
      for (const s in totals) {
        if (!acc[s]) acc[s] = [0, 0];
        acc[s][0] += totals[s][0];
        acc[s][1] += totals[s][1];
      }
      if (--pendingByDay[w.day] === 0) {
        run.dayData[w.day] = acc;
        run.daySource[w.day] = "scan";
        if (isSettledDay(w.day, run.startedAt)) scannedMemo[run.node + "|" + w.day] = acc;
      }
      scheduleRender();
    });
    run.scanDone = true;
  }

  // Payer-side and node-side views of the same payouts must agree exactly;
  // if they don't, say so (flag, don't guess).
  function crossCheck(run) {
    run.mismatches = [];
    run.compared = 0;
    for (const day of run.days) {
      if (run.daySource[day] !== "scan" || !run.payoutDays[day]) continue;
      run.compared++;
      for (const s in PAYOUT_STREAMS) {
        const a = (run.payoutTotals[day][s] || [0])[0];
        const b = (run.dayData[day][s] || [0])[0];
        if (a !== b) run.mismatches.push(day + " " + (DATA.streamLabels[s] || s) + ": payer side " + hbarFull(a) + " vs node side " + hbarFull(b));
      }
    }
  }

  // Effective per-day totals: the fully known day if we have it, else payouts only.
  function effectiveDays(run) {
    const out = [];
    for (const day of run.days) {
      if (run.dayData[day]) out.push({ day: day, totals: run.dayData[day], status: "full" });
      else if (run.payoutDays[day]) out.push({ day: day, totals: run.payoutTotals[day], status: "payouts" });
      else out.push({ day: day, totals: {}, status: "pending" });
    }
    return out;
  }

  // ---------- daily ledger (gross): debit scan + historical price/balance ----------
  // Hand-ported from income.py's outgoing_by_day and mirror.py's
  // exchange_rate_at/balance_at (see module docstring) - keep in sync by hand.
  function debitUrl(node, lo, hiSec) {
    return "/api/v1/transactions?" + buildQuery([["account.id", node], ["type", "debit"],
      ["timestamp", lo], ["timestamp", "lt:" + hiSec], ["order", "asc"], ["limit", "100"]]);
  }
  // A single abort controller, created the first time either the classified
  // view's per-day price column or the ledger view's outgoing/balance fetch
  // needs it - whichever comes first.
  function ensureLedgerController(run) {
    if (!run.ledgerController) {
      run.ledgerController = new AbortController();
      run.controller.signal.addEventListener("abort", function () { run.ledgerController.abort(); }, { once: true });
    }
    return run.ledgerController;
  }
  async function fetchOutgoing(run, controller) {
    const signal = controller.signal;
    const outgoing = {};
    const tasks = run.days.map(function (day) {
      const base = dateToEpoch(day);
      return { day: day, lo: "gte:" + base, hi: base + 86400 };
    });
    await runQueue(tasks, CONCURRENCY, controller, async function (t) {
      let total = 0;
      await paginate(debitUrl(run.node, t.lo, t.hi), signal, function (data) {
        for (const tx of (data.transactions || [])) {
          const debited = -(netTransfers(tx)[run.node] || 0);
          if (debited > 0) total += debited;
        }
      });
      outgoing[t.day] = total;
    });
    run.outgoing = outgoing;
  }
  // The "closing" moment of a UTC day - matches ledger.py's _day_close_epoch,
  // so a daily rate/balance values that day the same way the CLI/HTML report does.
  function dayCloseEpoch(day) { return dateToEpoch(addDaysStr(day, 1)) - 1; }
  async function fetchDailyRates(run, controller) {
    const signal = controller.signal;
    const rates = {};
    await runQueue(run.days.slice(), CONCURRENCY, controller, async function (day) {
      const sec = dayCloseEpoch(day);
      try {
        const json = await apiGet("/api/v1/network/exchangerate?" + buildQuery([["timestamp", sec.toFixed(9)]]), signal);
        const r = rateFromJson(json, sec);
        if (r != null) rates[day] = r;
      } catch (err) {
        if (err.name === "AbortError") throw err;
        // optional enrichment, like mirror.py's exchange_rate_at: leave this day unrated, don't fail the run
      }
    });
    run.rates = rates;
  }
  async function fetchDailyBalances(run, controller) {
    const signal = controller.signal;
    const balances = {};
    await runQueue(run.days.slice(), CONCURRENCY, controller, async function (day) {
      const sec = dayCloseEpoch(day);
      try {
        const json = await apiGet("/api/v1/balances?" + buildQuery([["account.id", run.node], ["timestamp", sec.toFixed(9)]]), signal);
        const rows = (json && json.balances) || [];
        if (rows.length) balances[day] = rows[0].balance;
      } catch (err) {
        if (err.name === "AbortError") throw err;
      }
    });
    run.balances = balances;
  }
  // Each day's historical HBAR/USD price - shared by the classified view's
  // per-day price column and the ledger view's daily income, so it's fetched
  // once regardless of which view is showing.
  function ensureDailyRates(run) {
    if (run.ratesRequested) return;
    run.ratesRequested = true;
    run.ratesLoading = true;
    run.ratesError = null;
    const controller = ensureLedgerController(run);
    fetchDailyRates(run, controller).then(function () {
      run.ratesLoading = false;
      if (run === current) scheduleRender();
    }, function (err) {
      run.ratesLoading = false;
      if (err.name !== "AbortError") run.ratesError = err.message;
      if (run === current) scheduleRender();
    });
  }
  function ensureLedgerData(run) {
    if (run.ledgerRequested) return;
    run.ledgerRequested = true;
    run.ledgerLoading = true;
    run.ledgerError = null;
    ensureDailyRates(run);
    const controller = ensureLedgerController(run);
    Promise.all([fetchOutgoing(run, controller), fetchDailyBalances(run, controller)]).then(function () {
      run.ledgerLoading = false;
      if (run === current) scheduleRender();
    }, function (err) {
      run.ledgerLoading = false;
      if (err.name !== "AbortError") run.ledgerError = err.message;
      if (run === current) scheduleRender();
    });
  }
  // Incoming comes from the same per-day totals the classified view already
  // computed (every credit lands in some stream, worst case other_credit) -
  // see income.py's incoming_by_day docstring for why no separate fetch is needed.
  function ledgerRows(run, days) {
    const outgoing = run.outgoing || {};
    const rates = run.rates || {};
    const balances = run.balances || {};
    return days.map(function (d) {
      let inc = 0;
      for (const s in d.totals) inc += d.totals[s][0];
      const out = Object.prototype.hasOwnProperty.call(outgoing, d.day) ? outgoing[d.day] : 0;
      const net = inc - out;
      const rate = Object.prototype.hasOwnProperty.call(rates, d.day) ? rates[d.day] : null;
      const balance = Object.prototype.hasOwnProperty.call(balances, d.day) ? balances[d.day] : null;
      return {
        day: d.day, status: d.status, incoming: inc, outgoing: out, net: net, rate: rate,
        incomeUsd: rate != null ? (net / TINYBARS_PER_HBAR) * rate : null, balance: balance,
      };
    });
  }
  function ledgerTotals(rows) {
    const sum = function (f) { return rows.reduce(function (s, r) { return s + r[f]; }, 0); };
    const allRated = rows.length > 0 && rows.every(function (r) { return r.incomeUsd !== null; });
    return { net: sum("net"), incoming: sum("incoming"), outgoing: sum("outgoing"), incomeUsd: allRated ? sum("incomeUsd") : null };
  }
  function ledgerBodyHtml(run, days) {
    const rows = ledgerRows(run, days);
    const t = ledgerTotals(rows);
    const totalNet = t.net, totalIncoming = t.incoming, totalOutgoing = t.outgoing, totalIncomeUsd = t.incomeUsd;

    const parts = [];
    parts.push('<div class="hero"><div class="hero-label">Total net HBAR received</div>' +
      '<div class="hero-value">' + hbarHtml(totalNet) + ' HBAR</div>' +
      (totalIncomeUsd != null ? '<div class="hero-usd">≈ ' + escapeHtml(USD_FMT.format(totalIncomeUsd)) + ' USD</div>' : '') +
      '<div class="rate-note">Every credit minus every debit for this account, with no fee/reward/staking split. ' +
      'Valued day by day at Hedera&rsquo;s on-chain HBAR/USD exchange rate as of each day&rsquo;s close - not today&rsquo;s rate. ' +
      'This is a gross figure, not just node income; see the daily detail below for incoming/outgoing and the account balance.</div></div>');

    if (run.ledgerLoading) parts.push('<div class="progress-panel">Fetching daily outgoing HBAR, price, and balance history...</div>');
    if (run.ledgerError) parts.push('<div class="warning">&#9888; Some ledger data could not be fetched (' + escapeHtml(run.ledgerError) + '); figures below may be incomplete. Run the report again to retry.</div>');

    const rowsHtml = rows.map(function (r) {
      const price = r.rate != null ? '$' + r.rate.toFixed(5) : '&mdash;';
      const income = r.incomeUsd != null ? escapeHtml(USD_FMT.format(r.incomeUsd)) : '&mdash;';
      const balance = r.balance != null ? hbarHtml(r.balance) + ' HBAR' : '&mdash;';
      return '<tr' + (r.status !== "full" ? ' class="prelim"' : '') + '><td>' + escapeHtml(r.day) + '</td>' +
        '<td class="num">' + hbarHtml(r.net) + ' HBAR</td>' +
        '<td class="num">' + price + '</td>' +
        '<td class="num">' + income + '</td>' +
        '<td class="num">' + hbarHtml(r.incoming) + ' HBAR</td>' +
        '<td class="num">' + hbarHtml(r.outgoing) + ' HBAR</td>' +
        '<td class="num">' + balance + '</td></tr>';
    }).join("");
    const totalRow = '<tr class="total-row"><td>Total</td><td class="num">' + hbarHtml(totalNet) + ' HBAR</td><td class="num"></td>' +
      '<td class="num">' + (totalIncomeUsd != null ? escapeHtml(USD_FMT.format(totalIncomeUsd)) : '&mdash;') + '</td>' +
      '<td class="num">' + hbarHtml(totalIncoming) + ' HBAR</td><td class="num">' + hbarHtml(totalOutgoing) + ' HBAR</td><td class="num"></td></tr>';

    parts.push('<h2>Daily ledger</h2><div class="toolbar"><button type="button" class="primary" id="ledger-csv-btn">Download CSV</button>' +
      '<span class="muted">HBAR to 2 decimals; hover a number for full precision.</span></div>' +
      '<table><tr><th>Date (UTC)</th><th class="num">Net HBAR</th><th class="num">HBAR Price</th>' +
      '<th class="num">Daily Income</th><th class="num">Incoming</th><th class="num">Outgoing</th><th class="num">Balance</th></tr>' +
      rowsHtml + totalRow + '</table>');
    return parts.join("");
  }
  // ---------- CSV export: mirrors the on-screen tables (same headers, rows, rounding) ----------
  // Numbers carry no thousands separators or "HBAR" suffix so spreadsheets read them as numbers.
  function csvHbar(tb) { return (tb / TINYBARS_PER_HBAR).toFixed(2); }
  function csvPrice(rate) { return rate != null ? "$" + rate.toFixed(5) : ""; }
  function csvUsd(v) { return v != null ? "$" + v.toFixed(2) : ""; }
  function csvCell(v) {
    const s = String(v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  function csvHeader(run) {
    return [["Node account", nodeLabel(run.node)], ["Period (UTC)", run.start + " through " + run.through], []];
  }
  function saveCsv(filename, rows) {
    const text = rows.map(function (r) { return r.map(csvCell).join(","); }).join("\r\n") + "\r\n";
    // BOM so Excel reads it as UTF-8 (the "≈" and em dashes in labels).
    const blob = new Blob(["﻿" + text], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }
  function downloadLedgerCsv(run, rows) {
    const t = ledgerTotals(rows);
    const out = csvHeader(run).concat([["Daily ledger"],
      ["Date (UTC)", "Net HBAR", "HBAR Price", "Daily Income", "Incoming", "Outgoing", "Balance"]]);
    for (const r of rows) {
      out.push([r.day, csvHbar(r.net), csvPrice(r.rate), csvUsd(r.incomeUsd), csvHbar(r.incoming), csvHbar(r.outgoing),
        r.balance != null ? csvHbar(r.balance) : ""]);
    }
    out.push(["Total", csvHbar(t.net), "", csvUsd(t.incomeUsd), csvHbar(t.incoming), csvHbar(t.outgoing), ""]);
    saveCsv(run.node + "_" + run.start + "_through_" + run.through + "_ledger.csv", out);
  }

  // ---------- rendering ----------
  let groupBy = "auto";
  let viewMode = "classified";
  function streamSummary(run, days) {
    const counts = { full: 0, payouts: 0, pending: 0 };
    const streamTotals = {};
    const streamUsd = {};     // stream -> {usd, missing} - summed day by day at that day's own rate, not one flat current rate
    const categoryTotals = {};
    for (const d of days) {
      counts[d.status]++;
      const dailyRate = (run.rates || {})[d.day];
      for (const s in d.totals) {
        if (!streamTotals[s]) streamTotals[s] = [0, 0];
        streamTotals[s][0] += d.totals[s][0];
        streamTotals[s][1] += d.totals[s][1];
        const cat = DATA.category[s] || s;
        categoryTotals[cat] = (categoryTotals[cat] || 0) + d.totals[s][0];
        if (!streamUsd[s]) streamUsd[s] = { usd: 0, missing: false };
        if (dailyRate != null) streamUsd[s].usd += (d.totals[s][0] / TINYBARS_PER_HBAR) * dailyRate;
        else streamUsd[s].missing = true;
      }
    }
    return { counts: counts, streamTotals: streamTotals, streamUsd: streamUsd, categoryTotals: categoryTotals };
  }
  function renderReport(run) {
    if (run !== current) return;
    ensureDailyRates(run);  // both views show a price derived from each day's own historical rate
    const days = effectiveDays(run);
    const cached = run.days.filter(function (d) { return run.daySource[d] === "cache" || run.daySource[d] === "memo"; }).length;
    const summary = streamSummary(run, days);
    const counts = summary.counts, streamTotals = summary.streamTotals, streamUsd = summary.streamUsd, categoryTotals = summary.categoryTotals;
    const busy = !run.scanDone && !run.stopped && !run.error;
    const parts = [];

    parts.push('<div class="meta">Node account <strong>' + escapeHtml(nodeLabel(run.node)) + '</strong> &middot; ' +
      escapeHtml(run.start) + ' through ' + escapeHtml(run.through) + ' (UTC, ' + run.days.length + ' day' + (run.days.length === 1 ? '' : 's') + ')' +
      (cached ? ' &middot; ' + cached + ' day(s) already known' : '') + '</div>');

    parts.push(progressHtml(run, counts, busy));

    const warnings = run.notes.slice();
    if (run.error) warnings.push("Mirror node problem: " + run.error + ". Showing what was loaded; run again to retry.");
    if (run.previewError && !run.scanDone) warnings.push("The quick payout preview failed (" + run.previewError + "); the full scan continues and its totals are unaffected.");
    if ((streamTotals["fees_and_rewards_combined"] || [0])[0]) {
      warnings.push("Some credits debited both 0.0.802 and 0.0.801 in the same transaction (fees_and_rewards_combined). This is not expected under the current design and needs manual review.");
    }
    if (run.mismatches.length) {
      warnings.push("Payer-side and node-side payout totals disagree on " + run.mismatches.length + " day/revenue type(s) - needs manual review: " + run.mismatches.slice(0, 5).join("; ") + (run.mismatches.length > 5 ? "; ..." : ""));
    }
    if (warnings.length) parts.push(warnings.map(function (w) { return '<div class="warning">&#9888; ' + escapeHtml(w) + '</div>'; }).join(""));

    const income = (categoryTotals["fee_revenue"] || 0) + (categoryTotals["network_reward"] || 0);
    const anyData = Object.keys(streamTotals).length > 0;
    if (!anyData && !busy && !run.error) {
      parts.push('<div class="warning">No credits to ' + escapeHtml(run.node) + ' between ' + escapeHtml(run.start) + ' and ' + escapeHtml(run.through) +
        '. Check the node and dates; you can also run <code>python run.py --node-account ' + escapeHtml(run.node) + ' --check-eligibility</code>.</div>');
    }
    parts.push('<h2>Summary</h2>');
    if (viewMode === "ledger") {
      ensureLedgerData(run);
      parts.push(ledgerBodyHtml(run, days));
    } else {
      parts.push('<div class="hero"><div class="hero-label">Total node income (fee revenue + network reward)' +
        (counts.full < run.days.length ? ' &middot; preliminary until the scan finishes' : '') + '</div>' +
        '<div class="hero-value">' + hbarHtml(income) + ' HBAR</div>' +
        (rate ? '<div class="hero-usd">≈ ' + escapeHtml(usdText(income)) + ' USD</div>' : '') +
        rateNoteHtml() + '</div>');
      if (anyData) {
        parts.push(streamTableHtml(streamTotals, streamUsd, run));
        parts.push(periodTableHtml(run, days));
        parts.push(rawDetailHtml(days));
      }
    }
    const openDetail = document.querySelector("details.raw-detail[open]") !== null;
    $("report-results").innerHTML = parts.join("");
    if (openDetail) { const d = document.querySelector("details.raw-detail"); if (d) d.open = true; }
    const gb = $("group-by");
    if (gb) gb.addEventListener("change", function () { groupBy = gb.value; rerender(); });
    const csv = $("csv-btn");
    if (csv) csv.addEventListener("click", function () { downloadCsv(run, effectiveDays(run)); });
    const ledgerCsv = $("ledger-csv-btn");
    if (ledgerCsv) ledgerCsv.addEventListener("click", function () { downloadLedgerCsv(run, ledgerRows(run, effectiveDays(run))); });
    const stop = $("stop-btn");
    if (stop) stop.addEventListener("click", function () { if (current) current.controller.abort(); });
  }

  function progressHtml(run, counts, busy) {
    const elapsed = (performance.now() - run.t0) / 1000;
    if (!busy) {
      if (run.stopped) {
        return '<div class="progress-panel">Stopped. Daily payouts and rewards ' + (run.payoutDone ? 'are loaded for every day since ' + (PAYOUT_START || 'the cutover') : 'were not fully loaded') +
          '; direct query payments are included for ' + counts.full + ' of ' + run.days.length + ' day(s). Days not fully scanned are shown in <em>italics</em>. Run again to finish (fully scanned days are remembered in this tab).</div>';
      }
      if (run.error) return "";
      const fresh = run.days.filter(function (d) { return run.daySource[d] === "scan"; }).length;
      const check = run.compared && !run.mismatches.length
        ? ' <span class="ok-note">&#10003; Payer-side and node-side payout totals match (' + run.compared + ' day' + (run.compared === 1 ? '' : 's') + ' compared).</span>' : '';
      return '<div class="progress-panel">Complete: every credit to this node classified for all ' + run.days.length + ' day(s)' +
        (fresh ? ' (' + run.txSeen.toLocaleString("en-US") + ' credits scanned in ' + run.pages.toLocaleString("en-US") + ' pages, ' + fmtDuration(elapsed) + ')' : ' (already known, no network needed)') +
        '.' + check + '</div>';
    }
    // Remaining work in pages, from each window's measured credit density
    // (credits are wildly uneven: one bot can add ~14,000/day to a node), not
    // from how much of the calendar range is covered.
    let doneSpan = 0, doneTx = 0, remainingTx = 0, unknownSpan = 0;
    for (const w of (run.windows || [])) {
      if (w.pos > w.loSec) { doneSpan += w.pos - w.loSec; doneTx += w.txs; }
    }
    const avgDensity = doneSpan ? doneTx / doneSpan : 0;
    for (const w of (run.windows || [])) {
      if (w.done) continue;
      const density = w.pos > w.loSec ? w.txs / (w.pos - w.loSec) : (w.hint != null ? w.hint : null);
      if (density == null) unknownSpan += w.hi - w.pos;
      else remainingTx += (w.hi - w.pos) * density;
    }
    remainingTx += unknownSpan * avgDensity;
    const remainingPages = Math.ceil(remainingTx / 100);
    const frac = run.pages ? Math.min(0.99, run.pages / (run.pages + remainingPages)) : 0;
    const scanElapsed = (performance.now() - (run.scanStart || run.t0)) / 1000;
    const pageRate = scanElapsed > 2 ? run.pages / scanElapsed : 0;
    const eta = pageRate && run.pages > 20 ? "~" + fmtDuration(remainingPages / pageRate) + " left (~" + remainingPages.toLocaleString("en-US") + " pages, estimate firms up as it goes)" : "estimating time left...";
    const legacyDays = run.days.length - (run.payoutEligible || 0) - run.days.filter(function (d) { return run.daySource[d] === "cache" || run.daySource[d] === "memo"; }).length;
    const head = (!run.payoutDone && !run.previewError) ? 'Loading daily payouts and rewards...'
      : (run.payoutDone && run.payoutEligible ? 'Daily payouts, rewards and staking loaded in ' + fmtDuration(run.payoutSecs || 0) + '. Now scanning direct query payments for the complete picture...'
        : 'Scanning every credit to this node...') +
        (legacyDays > 0 && PAYOUT_START ? ' Days before ' + PAYOUT_START + ' (legacy per-transaction fees) appear as their scan completes.' : '');
    return '<div class="progress-panel"><div class="progress-row"><strong>' + head + '</strong>' +
      '<button type="button" class="secondary" id="stop-btn">Stop scanning</button></div>' +
      '<progress max="1" value="' + frac.toFixed(4) + '"></progress>' +
      '<div class="muted">' + Math.floor(frac * 100) + '% &middot; ' + counts.full + ' of ' + run.days.length + ' day(s) fully scanned &middot; ' +
      run.txSeen.toLocaleString("en-US") + ' credits in ' + run.pages.toLocaleString("en-US") + ' pages &middot; ' + fmtDuration(elapsed) + ' elapsed &middot; ' + eta +
      (retryCount ? ' &middot; ' + retryCount + ' retried request(s)' : '') + '</div></div>';
  }

  function sortedStreams(streamTotals) {
    const order = Object.keys(DATA.streamLabels);
    return Object.keys(streamTotals).sort(function (a, b) {
      const ca = DATA.categoryOrder.indexOf(DATA.category[a]), cb = DATA.categoryOrder.indexOf(DATA.category[b]);
      return ca !== cb ? ca - cb : order.indexOf(a) - order.indexOf(b);
    });
  }
  function streamTableHtml(streamTotals, streamUsd, run) {
    const keys = sortedStreams(streamTotals);
    const rows = keys.map(function (s) {
      const u = streamUsd[s] || { usd: 0, missing: false };
      const usdCell = (run.ratesLoading && u.usd === 0)
        ? '<span class="muted">&hellip;</span>'
        : escapeHtml(USD_FMT.format(u.usd)) + (u.missing ? '*' : '');
      return '<tr><td>' + escapeHtml(DATA.streamLabels[s] || s) + '</td><td>' + badge(DATA.category[s] || s) + '</td>' +
        '<td class="num">' + hbarHtml(streamTotals[s][0]) + '</td>' +
        '<td class="num">' + usdCell + '</td></tr>';
    }).join("");
    const anyMissing = keys.some(function (s) { return streamUsd[s] && streamUsd[s].missing; });
    const note = run.ratesLoading
      ? '<div class="rate-note">Fetching each day&rsquo;s historical HBAR/USD price&hellip;</div>'
      : (anyMissing ? '<div class="rate-note">* some day(s) in this range could not be priced; this total only includes the days that were.</div>' : '');
    return '<h2>Totals by revenue type</h2><table><tr><th>Revenue type</th><th>Category</th><th class="num">HBAR</th>' +
      '<th class="num">≈ USD (daily price)</th></tr>' + rows + '</table>' + note;
  }

  // Daily/monthly breakdown rows, shared by the on-screen table and its CSV.
  function periodData(run, days) {
    const monthly = groupBy === "month" || (groupBy === "auto" && run.days.length > 62);
    const periods = [];
    const byKey = {};
    for (const d of days) {
      const key = monthly ? d.day.slice(0, 7) : d.day;
      if (!byKey[key]) {
        byKey[key] = { key: key, cats: {}, prelim: false, pending: false, rateSum: 0, rateCount: 0, incomeUsd: 0, usdMissing: false };
        periods.push(byKey[key]);
      }
      const p = byKey[key];
      if (d.status === "payouts") p.prelim = true;
      if (d.status === "pending") p.pending = true;
      let dayIncome = 0;
      for (const s in d.totals) {
        const cat = DATA.category[s] || s;
        p.cats[cat] = (p.cats[cat] || 0) + d.totals[s][0];
        if (cat === "fee_revenue" || cat === "network_reward") dayIncome += d.totals[s][0];
      }
      const dayRate = (run.rates || {})[d.day];
      if (dayRate != null) { p.rateSum += dayRate; p.rateCount += 1; }
      // Each day's income at that day's own price, so a monthly row is the sum of its days.
      if (dayRate != null) p.incomeUsd += (dayIncome / TINYBARS_PER_HBAR) * dayRate;
      else if (dayIncome) p.usdMissing = true;
    }
    // not_node_income is excluded here - it isn't node operating income, so it
    // doesn't belong in a breakdown of node revenue (still visible in the
    // "Totals by revenue type" table above, via its badge).
    const usedCats = DATA.categoryOrder.filter(function (c) {
      return c !== "not_node_income" && periods.some(function (p) { return p.cats[c]; });
    });
    const totalCats = {};
    let totalRateSum = 0, totalRateCount = 0;
    for (const p of periods) {
      usedCats.forEach(function (c) { totalCats[c] = (totalCats[c] || 0) + (p.cats[c] || 0); });
      totalRateSum += p.rateSum;
      totalRateCount += p.rateCount;
      p.income = (p.cats["fee_revenue"] || 0) + (p.cats["network_reward"] || 0);
      p.avgRate = p.rateCount ? p.rateSum / p.rateCount : null;
      p.note = p.pending ? "(loading)" : (p.prelim ? "(payouts only so far)" : "");
    }
    return {
      monthly: monthly, periods: periods, usedCats: usedCats, totalCats: totalCats,
      totalIncomeUsd: periods.reduce(function (s, p) { return s + p.incomeUsd; }, 0),
      totalUsdMissing: periods.some(function (p) { return p.usdMissing; }),
      totalIncome: (totalCats["fee_revenue"] || 0) + (totalCats["network_reward"] || 0),
      totalAvgRate: totalRateCount ? totalRateSum / totalRateCount : null,
    };
  }
  function periodTableHtml(run, days) {
    const pd = periodData(run, days);
    const monthly = pd.monthly, usedCats = pd.usedCats, totalCats = pd.totalCats;
    const rows = pd.periods.map(function (p) {
      const mark = p.note ? ' <span class="muted">' + p.note + '</span>' : '';
      return '<tr' + (p.prelim || p.pending ? ' class="prelim"' : '') + '><td>' + escapeHtml(p.key) + mark + '</td>' +
        usedCats.map(function (c) { return '<td class="num">' + (p.cats[c] ? hbarHtml(p.cats[c]) : '<span class="muted">-</span>') + '</td>'; }).join("") +
        '<td class="num"><strong>' + hbarHtml(p.income) + '</strong></td>' +
        '<td class="num">' + (p.avgRate != null ? '$' + p.avgRate.toFixed(5) : (run.ratesLoading ? '<span class="muted">&hellip;</span>' : '<span class="muted">-</span>')) + '</td></tr>';
    }).join("");
    const totalRow = '<tr class="total-row"><td>Total</td>' +
      usedCats.map(function (c) { return '<td class="num">' + hbarHtml(totalCats[c] || 0) + '</td>'; }).join("") +
      '<td class="num">' + hbarHtml(pd.totalIncome) + '</td>' +
      '<td class="num">' + (pd.totalAvgRate != null ? '$' + pd.totalAvgRate.toFixed(5) : '<span class="muted">-</span>') + '</td></tr>';
    const toolbar = '<div class="toolbar"><label>Group by <select id="group-by">' +
      ["auto", "day", "month"].map(function (v) { return '<option value="' + v + '"' + (groupBy === v ? ' selected' : '') + '>' + (v === "auto" ? "Auto" : v === "day" ? "Day" : "Month") + '</option>'; }).join("") +
      '</select></label><button type="button" class="primary" id="csv-btn">Download CSV</button>' +
      '<span class="muted">HBAR to 2 decimals; hover a number for full precision.</span></div>';
    return '<h2>' + (monthly ? 'Monthly' : 'Daily') + ' breakdown (HBAR)</h2>' + toolbar +
      '<table class="breakdown"><tr><th>' + (monthly ? 'Month' : 'Date (UTC)') + '</th>' +
      usedCats.map(function (c) { return '<th class="num">' + escapeHtml(DATA.categoryLabels[c] || c) + '</th>'; }).join("") +
      '<th class="num">Node income</th><th class="num">Avg HBAR Price</th></tr>' + rows + totalRow + '</table>';
  }

  function rawDetailHtml(days) {
    const rows = [];
    for (const d of days) {
      for (const s of Object.keys(d.totals).sort()) {
        const [tb] = d.totals[s];
        rows.push('<tr' + (d.status !== "full" ? ' class="prelim"' : '') + '><td>' + escapeHtml(d.day) + '</td><td>' + escapeHtml(DATA.streamLabels[s] || s) +
          '</td><td>' + badge(DATA.category[s] || s) + '</td><td class="num">' + hbarFull(tb) + '</td></tr>');
      }
    }
    return '<details class="raw-detail"><summary>Per-day, per-revenue-type detail (' + rows.length + ' rows, full precision)</summary>' +
      '<table><tr><th>Date (UTC)</th><th>Revenue type</th><th>Category</th><th class="num">HBAR</th></tr>' + rows.join("") + '</table></details>';
  }

  // Same two tables as the classified view, top to bottom, each with its totals.
  function downloadCsv(run, days) {
    const summary = streamSummary(run, days);
    const pd = periodData(run, days);
    const out = csvHeader(run);
    out.push(["Totals by revenue type"], ["Revenue type", "Category", "HBAR", "≈ USD (daily price)"]);
    let streamHbar = 0, streamUsdTotal = 0, anyMissing = false;
    for (const s of sortedStreams(summary.streamTotals)) {
      const tb = summary.streamTotals[s][0];
      const u = summary.streamUsd[s];
      streamHbar += tb;
      streamUsdTotal += u.usd;
      anyMissing = anyMissing || u.missing;
      out.push([DATA.streamLabels[s] || s, DATA.categoryLabels[DATA.category[s]] || DATA.category[s] || s,
        csvHbar(tb), csvUsd(u.usd) + (u.missing ? "*" : "")]);
    }
    out.push(["Total (all types)", "", csvHbar(streamHbar), csvUsd(streamUsdTotal) + (anyMissing ? "*" : "")]);
    if (anyMissing) out.push(["* some day(s) in this range could not be priced; USD only includes the days that were."]);
    out.push([]);
    out.push([(pd.monthly ? "Monthly" : "Daily") + " breakdown (HBAR)"]);
    out.push([pd.monthly ? "Month" : "Date (UTC)"]
      .concat(pd.usedCats.map(function (c) { return (DATA.categoryLabels[c] || c) + " (HBAR)"; }),
        ["Node income (HBAR)", "Node income (USD)", "Avg HBAR Price"]));
    for (const p of pd.periods) {
      out.push([p.key + (p.note ? " " + p.note : "")]
        .concat(pd.usedCats.map(function (c) { return p.cats[c] ? csvHbar(p.cats[c]) : ""; }),
          [csvHbar(p.income), csvUsd(p.incomeUsd) + (p.usdMissing ? "*" : ""), csvPrice(p.avgRate)]));
    }
    out.push(["Total"].concat(pd.usedCats.map(function (c) { return csvHbar(pd.totalCats[c] || 0); }),
      [csvHbar(pd.totalIncome), csvUsd(pd.totalIncomeUsd) + (pd.totalUsdMissing ? "*" : ""), csvPrice(pd.totalAvgRate)]));
    if (pd.totalUsdMissing) out.push(["* some day(s) could not be priced; USD only includes the days that were."]);
    saveCsv(run.node + "_" + run.start + "_through_" + run.through + ".csv", out);
  }

  $("run-report-btn").addEventListener("click", runReport);

  // ---------- single transaction lookup ----------
  // Returns a mirror node path. HashScan links carry the transaction id in
  // ?tid= and the consensus timestamp in the path; a bare timestamp is looked
  // up by timestamp.
  function txLookupPath(raw) {
    raw = raw.trim();
    let candidate = raw;
    if (/^https?:\/\//i.test(raw)) {
      try {
        const u = new URL(raw);
        const tid = u.searchParams.get("tid");
        const seg = (u.pathname.match(/transaction\/([^/]+)/) || [])[1];
        candidate = tid || (seg ? decodeURIComponent(seg) : raw);
      } catch (e) { candidate = raw; }
    }
    if (/^\d+\.\d+$/.test(candidate)) return { path: "/api/v1/transactions?timestamp=" + candidate, label: candidate };
    const m = candidate.match(/^(\d+\.\d+\.\d+)@(\d+)\.(\d+)$/);
    const id = m ? (m[1] + "-" + m[2] + "-" + m[3]) : candidate;
    return { path: "/api/v1/transactions/" + encodeURIComponent(id), label: id };
  }
  function tsIso(ts) {
    const [sec, nanos] = tsKey(ts);
    return new Date(sec * 1000).toISOString().slice(0, 19) + "." + String(nanos).padStart(9, "0") + " UTC";
  }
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
    return escapeHtml(template.replace("{account}", account).replace("{amount}", hbarFull(amount)));
  }

  let txSeq = 0;
  $("run-tx-btn").addEventListener("click", async function () {
    const rawTxId = $("tx-input").value.trim();
    if (current) { current.controller.abort(); current = null; }
    $("tx-results").innerHTML = "";
    $("report-results").innerHTML = "";
    if (!rawTxId) { setStatus("Enter a transaction ID.", true); return; }
    const lookup = txLookupPath(rawTxId);
    const txId = lookup.label;
    const mySeq = ++txSeq;
    try {
      setStatus("Looking up transaction...");
      const data = await apiGet(lookup.path);
      if (mySeq !== txSeq || current) return;
      const txs = data.transactions || [];
      setStatus("");
      if (!txs.length) { $("tx-results").innerHTML = '<div class="not-related">Transaction not found</div>'; return; }
      const tx = txs[0];
      const accounts = Array.from(new Set((tx.transfers || []).map(function (t) { return t.account; })))
        .filter(function (a) { return nodeInfo[a]; })
        .sort(cmpAccount);
      const results = [];
      for (const account of accounts) {
        const parts = classify(tx, account, DATA.cutoverTs);
        if (parts.length) results.push([account, parts]);
      }
      if (!results.length) { $("tx-results").innerHTML = '<div class="not-related">Transaction not related to Node Revenue</div>'; return; }
      const selected = nodeSelect.value;
      let total = 0;
      const rows = [];
      const lines = [];
      for (const [account, parts] of results) {
        for (const [stream, amount] of parts) {
          total += amount;
          rows.push('<tr' + (account === selected ? ' class="total-row"' : '') + '><td>' + escapeHtml(nodeLabel(account)) + '</td>' +
            '<td>' + escapeHtml(DATA.streamLabels[stream] || stream) + '</td><td>' + badge(DATA.category[stream] || stream) + '</td>' +
            '<td class="num">' + hbarFull(amount) + '</td>' + (rate ? '<td class="num">' + escapeHtml(usdText(amount)) + '</td>' : '') + '</tr>');
          lines.push("<li>" + describeCredit(account, stream, amount) + "</li>");
        }
      }
      const explain = lines.length > 3
        ? '<details><summary>What this means (' + lines.length + ' credits)</summary><ul>' + lines.join("") + '</ul></details>'
        : '<h2>What this means</h2><ul>' + lines.join("") + '</ul>';
      $("tx-results").innerHTML =
        '<div class="meta">Transaction <strong>' + escapeHtml(txId) + '</strong> &middot; consensus time ' + escapeHtml(tsIso(tx.consensus_timestamp)) +
        (tx.name ? ' &middot; ' + escapeHtml(tx.name) : '') + '</div>' +
        '<h2>Node revenue in this transaction</h2><table><tr><th>Node account</th><th>Revenue type</th><th>Category</th><th class="num">HBAR</th>' +
        (rate ? '<th class="num">≈ USD (current rate)</th>' : '') + '</tr>' + rows.join("") +
        '<tr class="total-row"><td>Total (' + results.length + ' node account' + (results.length === 1 ? '' : 's') + ')</td><td></td><td></td><td class="num">' + hbarFull(total) + '</td>' +
        (rate ? '<td class="num">' + escapeHtml(usdText(total)) + '</td>' : '') + '</tr></table>' + explain;
    } catch (err) {
      if (mySeq !== txSeq) return;
      if (err.status === 404) { setStatus(""); $("tx-results").innerHTML = '<div class="not-related">Transaction not found</div>'; }
      else if (err.status === 400) setStatus("That doesn't look like a valid transaction ID (expected 0.0.X-seconds-nanos, 0.0.X@seconds.nanos, or a HashScan transaction link).", true);
      else setStatus("Could not reach the mirror node: " + err.message, true);
    }
  });

  if (autoRun) runReport();
})();
"""
