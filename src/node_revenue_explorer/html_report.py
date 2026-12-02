"""Render a self-contained static HTML report: inputs, results, warnings.

No external CSS/JS (must open offline). Every number shown is tinybars
converted to HBAR for display; raw tinybars are kept in the CSV export.

Styling follows a small design system (CSS custom properties for light/dark,
a fixed categorical color order, status colors reserved for flagged states)
rather than ad hoc colors - see the project's dataviz skill. Categorical
hues are assigned in a fixed order and never reused for status; mixed_review
(a flagged, not-a-real-category state) deliberately uses the status
"warning" color plus an icon, not a 5th categorical hue.
"""
import html
from datetime import datetime, timezone

from .classify import CATEGORY, STREAM_LABELS, TINYBARS_PER_HBAR
from .mirror import MIRROR

DISCLAIMER = (
    "This report classifies HBAR credits by which account paid them, per the "
    "council node payment bulletin's rules. It is a classification aid, not "
    "accounting or tax advice — how each category should be treated in your "
    "financial statements is a matter for your own accountants. USD figures "
    "are informational conversions at Hedera's on-chain HBAR/USD exchange rate, "
    "not a price quote, valuation, or tax basis."
)

# Fixed display order + sentence-case labels for the 5 categories classify.py
# produces. Order matters: it's the categorical color assignment order, not
# just a display convenience (see the dataviz skill's color-formula).
CATEGORY_ORDER = ["fee_revenue", "network_reward", "staking_reward", "mixed_review", "not_node_income"]
CATEGORY_LABELS = {
    "fee_revenue": "Fee revenue",
    "network_reward": "Network reward",
    "staking_reward": "Staking reward",
    "mixed_review": "Needs review",
    "not_node_income": "Not node income",
}

STYLE = """
:root {
  /* Categorical hues (fee=slot1 blue, reward=slot2 orange, staking=slot3 aqua) are the
     documented-safe first-three-slot prefix of the dataviz skill's validated 8-hue
     order - run through scripts/validate_palette.js --pairs all: all hard gates pass
     in both light and dark. not_node_income deliberately uses a desaturated neutral
     (the "de-emphasis" role, not a 4th categorical hue - it's "this doesn't really
     count"). mixed_review deliberately uses the status "warning" color, not a 5th
     categorical hue, since it's a flagged state, always paired with an icon + label,
     never relying on hue alone (validated: CVD/normal-vision separation from the 3
     categorical hues both pass; only the categorical-only lightness-band check
     doesn't apply to it, since it isn't a categorical color). */
  color-scheme: light;
  --surface-1: #ffffff;
  --surface-page: #f9f9f9;
  --text-primary: #191919;
  --text-secondary: #666666;
  --border: rgba(11,11,11,0.10);
  --gridline: #e7e7e7;
  --cat-fee: #257de0;
  --cat-reward: #f47230;
  --cat-staking: #00b894;
  --cat-muted: #666666;
  --status-warning: #fbb315;
  --status-critical: #dc3c3d;
  --warning-bg: #fff4e5;
  --label-fee: #0b0b0b;
  --label-reward: #0b0b0b;
  --label-staking: #0b0b0b;
  --label-warning: #0b0b0b;
  --label-muted: #ffffff;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --surface-1: #191919;
    --surface-page: #0b0b0b;
    --text-primary: #efefef;
    --text-secondary: #9c9c9c;
    --border: rgba(255,255,255,0.10);
    --gridline: #303030;
    --cat-fee: #338ced;
    --cat-reward: #e76624;
    --cat-staking: #00a888;
    --cat-muted: #9c9c9c;
    --status-warning: #fbb315;
    --status-critical: #eb6263;
    --warning-bg: #3a2c05;
    --label-muted: #0b0b0b;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-1: #191919;
  --surface-page: #0b0b0b;
  --text-primary: #efefef;
  --text-secondary: #9c9c9c;
  --border: rgba(255,255,255,0.10);
  --gridline: #303030;
  --cat-fee: #338ced;
  --cat-reward: #e76624;
  --cat-staking: #00a888;
  --cat-muted: #9c9c9c;
  --status-warning: #fbb315;
  --status-critical: #eb6263;
  --warning-bg: #3a2c05;
  --label-muted: #0b0b0b;
}

* { box-sizing: border-box; }
body {
  font-family: system-ui, -apple-system, "Segoe UI", Arial, sans-serif;
  margin: 0; padding: 2rem 2.5rem 3rem;
  color: var(--text-primary); background: var(--surface-page);
}
.app-header { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: 0.1rem; }
h1.brand { font-size: 1.5rem; font-weight: 700; margin: 0; letter-spacing: -0.01em; }
.page-subtitle { font-size: 1.05rem; font-weight: 500; color: var(--text-secondary); margin: 0.1rem 0 1.25rem; }
h2 { font-size: 1.0rem; font-weight: 600; margin-top: 2rem; color: var(--text-primary); border-bottom: 1px solid var(--gridline); padding-bottom: 0.35rem; }
h2 + ul { margin: 0.5rem 0 1rem; padding-left: 1.3rem; font-size: 0.9rem; line-height: 1.6; }
.meta { color: var(--text-secondary); font-size: 0.88rem; margin-bottom: 1.1rem; line-height: 1.5; }

.theme-toggle {
  border: 1px solid var(--border); background: var(--surface-1); color: var(--text-primary);
  border-radius: 999px; padding: 0.35rem 0.9rem; font-size: 0.82rem; font-weight: 500; cursor: pointer;
}
.theme-toggle:hover { filter: brightness(0.97); }

.hero { margin: 0.5rem 0 1.25rem; }
.hero .hero-label { font-size: 0.78rem; color: var(--text-secondary); text-transform: uppercase; letter-spacing: 0.04em; }
.hero .hero-value { font-size: 2.4rem; font-weight: 600; line-height: 1.2; margin-top: 0.15rem; }

.stat-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 0.75rem; margin: 0.75rem 0 1.5rem; }
.stat-tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; padding: 0.85rem 1rem; }
.stat-tile .stat-value { font-size: 1.3rem; font-weight: 600; margin-top: 0.4rem; }

table { border-collapse: separate; border-spacing: 0; width: 100%; margin-top: 0.75rem; font-size: 0.88rem;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
th, td { border-bottom: 1px solid var(--gridline); padding: 0.5rem 0.7rem; text-align: left; }
tr:last-child td { border-bottom: none; }
th { background: var(--surface-page); color: var(--text-secondary); font-weight: 600; font-size: 0.75rem;
  text-transform: uppercase; letter-spacing: 0.03em; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
td.num { color: var(--text-primary); }
.hero .hero-usd { font-size: 1.15rem; font-weight: 500; margin-top: 0.1rem; }
.rate-note { font-size: 0.8rem; color: var(--text-secondary); margin-top: 0.25rem; max-width: 52rem; }
.stat-tile .stat-usd { font-size: 0.85rem; color: var(--text-secondary); margin-top: 0.15rem; }

.badge {
  display: inline-flex; align-items: center; gap: 0.3rem; padding: 0.2rem 0.65rem; border-radius: 999px;
  font-size: 0.78rem; font-weight: 600; white-space: nowrap;
}
.badge-fee_revenue { background: var(--cat-fee); color: var(--label-fee); }
.badge-network_reward { background: var(--cat-reward); color: var(--label-reward); }
.badge-staking_reward { background: var(--cat-staking); color: var(--label-staking); }
.badge-mixed_review { background: var(--status-warning); color: var(--label-warning); }
.badge-not_node_income { background: var(--cat-muted); color: var(--label-muted); }

.warning { background: var(--warning-bg); border: 1px solid var(--status-warning); padding: 0.6rem 0.9rem;
  border-radius: 8px; margin: 0.4rem 0; }
.disclaimer { margin-top: 2.5rem; padding: 0.9rem 1.1rem; background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 8px; font-size: 0.85rem; color: var(--text-secondary); }
.not-related { font-size: 1.15rem; font-weight: 600; color: var(--status-critical); padding: 1rem 1.25rem;
  border: 1px solid var(--status-critical); border-radius: 8px; display: inline-block; }
.error { font-size: 1rem; font-weight: 600; color: var(--status-critical); padding: 1rem 1.25rem;
  border: 1px solid var(--status-critical); border-radius: 8px; }

.forms { display: flex; gap: 1rem; flex-wrap: wrap; margin-bottom: 1.5rem; }
fieldset { border: 1px solid var(--border); background: var(--surface-1); border-radius: 10px; padding: 0.9rem 1.1rem; }
legend { font-size: 0.78rem; color: var(--text-secondary); padding: 0 0.3rem; text-transform: uppercase; letter-spacing: 0.03em; }
.field-help { font-size: 0.82rem; color: var(--text-secondary); margin: 0.3rem 0 0.6rem; max-width: 32rem; }
fieldset label { display: block; margin: 0.5rem 0; font-size: 0.9rem; color: var(--text-primary); }
fieldset input, fieldset select {
  margin-left: 0.4rem; padding: 0.3rem 0.55rem; border: 1px solid var(--border); border-radius: 6px;
  background: var(--surface-page); color: var(--text-primary); font: inherit;
}
fieldset button {
  margin-top: 0.7rem; padding: 0.45rem 1.1rem; cursor: pointer; border: none; border-radius: 999px;
  background: var(--cat-fee); color: #ffffff; font-weight: 600; font-size: 0.9rem;
}
fieldset button:hover { filter: brightness(1.08); }

details.category-help { margin: 1.25rem 0; border: 1px solid var(--border); background: var(--surface-1);
  border-radius: 10px; padding: 0.7rem 1.1rem; }
details.category-help summary { cursor: pointer; font-weight: 600; color: var(--text-primary); }
details.category-help table { margin-top: 0.8rem; }
details.category-help td, details.category-help th { vertical-align: top; }
.category-help-note { font-size: 0.85rem; color: var(--text-secondary); margin-top: 0.8rem; }
"""

THEME_RESTORE_JS = """
(function () {
  try {
    var saved = localStorage.getItem("nie-theme");
    if (saved) document.documentElement.setAttribute("data-theme", saved);
  } catch (e) {}
})();
"""

THEME_TOGGLE_JS = """
(function () {
  var btn = document.getElementById("theme-toggle");
  if (!btn) return;
  btn.addEventListener("click", function () {
    var root = document.documentElement;
    var current = root.getAttribute("data-theme");
    if (!current) current = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    var next = current === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try { localStorage.setItem("nie-theme", next); } catch (e) {}
  });
})();
"""

CATEGORY_HELP_HTML = f"""
<details class="category-help">
<summary>What do the Income categories mean?</summary>
<table>
<tr><th>Category</th><th>What it is</th><th>Where it comes from</th></tr>
<tr>
<td><span class="badge badge-fee_revenue">Fee revenue</span></td>
<td>Your node's share of transaction/query fees &mdash; real revenue for processing network activity.</td>
<td>Three underlying types bucketed together: a legacy per-transaction fee, the current daily payout from
the network's shared fee account, and a query payment sent directly to your node.</td>
</tr>
<tr>
<td><span class="badge badge-network_reward">Network reward</span></td>
<td>The reward your node earns just for actively participating in consensus (and, if applicable, for an
associated block node too).</td>
<td>Paid daily from the network's reward account, independent of transaction volume. Requires your node not
to have opted out of rewards.</td>
</tr>
<tr>
<td><span class="badge badge-staking_reward">Staking reward</span></td>
<td>HBAR staked to your node earning the standard network staking reward. <strong>Not node-operation
income.</strong></td>
<td>From the staking reward account &mdash; a staking payout, not something earned by running the node.</td>
</tr>
<tr>
<td><span class="badge badge-mixed_review">&#9888; Needs review</span></td>
<td>A transaction that doesn't fit the normal pattern &mdash; it pulled from both the fee account and the
reward account at once.</td>
<td>Not expected under the current design, so it's flagged rather than guessed at. Worth a manual look.</td>
</tr>
<tr>
<td><span class="badge badge-not_node_income">Not node income</span></td>
<td>A credit to your node's account that has nothing to do with running the node.</td>
<td>E.g. an unrelated transfer, or a fee from something like an HCS topic that happened to route a small
payment there.</td>
</tr>
</table>
<p class="category-help-note"><strong>Fee revenue</strong> and <strong>network reward</strong> are your
actual node-operation earnings. <strong>Staking reward</strong> and <strong>not node income</strong> land in
the same account but aren't node income. <strong>Needs review</strong> is a safety net for anything the tool
can't confidently classify. This is a classification aid, not accounting or tax advice.</p>
</details>
"""


def _forms_html(node="", start="", end="", basis="paid", tx=""):
    """Input forms for the local web server (webapp.py). Plain HTML GET forms -
    no JS, no fetch/CORS concerns, since the page is served from http://127.0.0.1
    rather than opened as a file:// static page (see PRD section 4/5.8)."""
    paid_sel = "selected" if basis == "paid" else ""
    earned_sel = "selected" if basis == "earned" else ""
    return f"""
<div class="forms">
<form method="get" action="/report">
<fieldset>
<legend>Date range report</legend>
<p class="field-help">See a node's revenue broken down by source (fees, network reward, staking reward, etc.) over any date range.</p>
<label>Node account<br><input type="text" name="node" value="{_e(node)}" placeholder="0.0.3" required></label>
<label>Start (UTC, inclusive)<br><input type="date" name="start" value="{_e(start)}"></label>
<label>End (UTC, exclusive)<br><input type="date" name="end" value="{_e(end)}"></label>
<label>Basis<br><select name="basis">
<option value="paid" {paid_sel}>Paid (calendar day of payout)</option>
<option value="earned" {earned_sel}>Earned (period the payout covers)</option>
</select></label>
<button type="submit">Run report</button>
</fieldset>
</form>
<form method="get" action="/transaction">
<fieldset>
<legend>Single transaction lookup</legend>
<p class="field-help">Look up a single transaction to understand its role in Node revenue.</p>
<label>Transaction ID<br><input type="text" name="tx" value="{_e(tx)}" placeholder="0.0.3-1700000000-123456789" required></label>
<button type="submit">Look up transaction</button>
</fieldset>
</form>
</div>
"""


def _e(value):
    return html.escape(str(value))


def _hbar(tinybars):
    return f"{tinybars / TINYBARS_PER_HBAR:,.8f}"


def _badge(category):
    label = CATEGORY_LABELS.get(category, category)
    icon = "&#9888; " if category == "mixed_review" else ""
    return f'<span class="badge badge-{_e(category)}">{icon}{_e(label)}</span>'


# One plain-language sentence per stream, for the transaction lookup's
# "What this means" summary - the detail table still carries the precise
# numbers; this is just the human-readable gloss on them.
_STREAM_DESCRIPTIONS = {
    "node_fee_daily": "{account} received {amount} HBAR as part of the network's daily fee payout.",
    "node_fee_legacy": "{account} received {amount} HBAR as a direct transaction fee (legacy per-transaction fee system).",
    "query_payment_direct": "{account} received {amount} HBAR as a direct payment for answering a paid query.",
    "reward_0.0.801": "{account} received {amount} HBAR as its daily network reward (consensus node, and possibly block node, combined).",
    "reward_consensus_node": "{account} received {amount} HBAR as its consensus node reward.",
    "reward_block_node": "{account} received {amount} HBAR as its block node reward.",
    "fees_and_rewards_combined": "{account} received {amount} HBAR from a transaction that unusually combined a fee and a reward payout — flagged for manual review.",
    "staking_reward_0.0.800": "{account} received {amount} HBAR as a staking reward — not node operating income.",
    "other_credit": "{account} received {amount} HBAR from a credit that doesn't match any known fee or reward pattern.",
}


def _describe_credit(account, stream, amount):
    template = _STREAM_DESCRIPTIONS.get(stream, "{account} received {amount} HBAR.")
    return template.format(account=_e(account), amount=_hbar(amount))


def _what_this_means_html(results):
    lines = [
        f"<li>{_describe_credit(r['node_account'], stream, amount)}</li>"
        for r in results
        for stream, amount in r["parts"]
    ]
    if not lines:
        return ""
    return f'<h2>What this means</h2>\n<ul>{"".join(lines)}</ul>'


def _usd(tinybars, usd_rate):
    value = tinybars / TINYBARS_PER_HBAR * usd_rate["usd_per_hbar"]
    if value and abs(value) < 0.01:
        return "&lt;$0.01"
    return f"${value:,.2f}"


def _hero_html(category_totals, usd_rate=None):
    total = category_totals.get("fee_revenue", 0) + category_totals.get("network_reward", 0)
    usd_html = ""
    if usd_rate:
        usd_html = (
            f'<div class="hero-usd">&asymp; {_usd(total, usd_rate)} USD</div>'
            f'<div class="rate-note">At Hedera&rsquo;s on-chain HBAR/USD exchange rate when this report was generated '
            f'(${usd_rate["usd_per_hbar"]:.5f} per HBAR, {_e(usd_rate["as_of"])}). An informational conversion at '
            f'that rate, not the value on the day received.</div>'
        )
    return (
        '<div class="hero"><div class="hero-label">Total node income (fee revenue + network reward)</div>'
        f'<div class="hero-value">{_hbar(total)} HBAR</div>{usd_html}</div>'
    )


def _stat_tiles_html(category_totals, usd_rate=None):
    tiles = []
    for cat in CATEGORY_ORDER:
        if cat not in category_totals:
            continue
        usd_html = f'<div class="stat-usd">&asymp; {_usd(category_totals[cat], usd_rate)}</div>' if usd_rate else ""
        tiles.append(
            f'<div class="stat-tile">{_badge(cat)}<div class="stat-value">{_hbar(category_totals[cat])} HBAR</div>'
            f'{usd_html}</div>'
        )
    if not tiles:
        return ""
    return f'<div class="stat-tiles">{"".join(tiles)}</div>'


def _page(title, body, form_html=""):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{_e(title)} - Hedera Node Revenue Explorer</title>
<style>{STYLE}</style>
<script>{THEME_RESTORE_JS}</script>
</head>
<body>
<div class="app-header">
<h1 class="brand">Hedera Node Revenue Explorer</h1>
<button class="theme-toggle" id="theme-toggle" type="button" aria-label="Toggle dark mode">Dark mode</button>
</div>
<div class="page-subtitle">{_e(title)}</div>
{form_html}
{CATEGORY_HELP_HTML}
{body}
<div class="disclaimer">{_e(DISCLAIMER)}</div>
<script>{THEME_TOGGLE_JS}</script>
</body>
</html>
"""


def _warnings_html(warnings):
    if not warnings:
        return ""
    items = "".join(f'<div class="warning">&#9888; {_e(w)}</div>' for w in warnings)
    return f"<h2>Warnings</h2>\n{items}"


def render_date_range_report(node_account, start, end, basis, mirror_url, totals, category_totals,
                              transactions_scanned, cutover, warnings, form_defaults=None, usd_rate=None):
    form_html = _forms_html(node=node_account, start=start, end=end, basis=basis) if form_defaults is not None else ""
    generated_at = datetime.now(timezone.utc).isoformat()
    meta = (
        f'<div class="meta">Node account <strong>{_e(node_account)}</strong> &middot; '
        f'{_e(start)} to {_e(end)} (UTC, end exclusive) &middot; basis: {_e(basis)}<br>'
        f'Mirror node: {_e(mirror_url)} &middot; generated {_e(generated_at)} &middot; '
        f'{transactions_scanned} credit transaction(s) scanned</div>'
    )

    cutover_html = ""
    if cutover:
        cutover_html = (
            f'<div class="meta">Regime B cutover (first credit to 0.0.802) resolved at '
            f'{_e(cutover)}</div>'
        )

    summary = f"""
<h2>Summary by category</h2>
{_hero_html(category_totals, usd_rate)}
{_stat_tiles_html(category_totals, usd_rate)}
"""

    detail_rows = "".join(
        f'<tr><td>{_e(day)}</td>'
        f'<td>{_e(STREAM_LABELS.get(stream, stream))}</td>'
        f'<td>{_badge(CATEGORY[stream])}</td>'
        f'<td class="num">{_hbar(tb)} HBAR</td>'
        f'<td class="num">{count}</td></tr>'
        for (day, stream), (tb, count) in sorted(totals.items())
    )
    detail = f"""
<h2>Daily detail</h2>
<table>
<tr><th>Date (UTC)</th><th>Stream</th><th>Category</th><th class="num">Total</th><th class="num">Transactions</th></tr>
{detail_rows}
</table>
"""

    body = meta + cutover_html + _warnings_html(warnings) + summary + detail
    return _page(f"Node revenue report: {node_account}", body, form_html)


def render_transaction_report(transaction_id, mirror_url, tx, results, related, warnings, form_defaults=None):
    form_html = _forms_html(tx=transaction_id) if form_defaults is not None else ""
    generated_at = datetime.now(timezone.utc).isoformat()
    meta = (
        f'<div class="meta">Transaction <strong>{_e(transaction_id)}</strong><br>'
        f'Mirror node: {_e(mirror_url)} &middot; generated {_e(generated_at)}</div>'
    )

    if tx is None:
        body = meta + '<div class="not-related">Transaction not found</div>'
        return _page(f"Node revenue: {transaction_id}", body, form_html)

    tx_meta = (
        f'<div class="meta">Consensus time: {_e(tx.get("consensus_timestamp"))} '
        f'({_e(ts_dt_safe(tx.get("consensus_timestamp")))})<br>'
        f'Type: {_e(tx.get("name"))} &middot; submitted via node: {_e(tx.get("node"))}</div>'
    )

    if not related:
        body = meta + tx_meta + '<div class="not-related">Transaction not related to Node Revenue</div>'
        return _page(f"Node revenue: {transaction_id}", body, form_html)

    rows = []
    for r in results:
        for stream, amount in r["parts"]:
            rows.append(
                f'<tr><td>{_e(r["node_account"])}</td>'
                f'<td>{_e(STREAM_LABELS.get(stream, stream))}</td>'
                f'<td>{_badge(CATEGORY[stream])}</td>'
                f'<td class="num">{_hbar(amount)} HBAR</td></tr>'
            )
    detail = f"""
<h2>Node revenue in this transaction</h2>
<table>
<tr><th>Node account</th><th>Stream</th><th>Category</th><th class="num">Amount</th></tr>
{''.join(rows)}
</table>
{_what_this_means_html(results)}
"""
    body = meta + tx_meta + _warnings_html(warnings) + detail
    return _page(f"Node revenue: {transaction_id}", body, form_html)


def render_home_page(default_start="", default_end=""):
    """GET / for the local web server: just the input forms, no results yet."""
    form_html = _forms_html(start=default_start, end=default_end)
    body = '<div class="meta">Enter a node account and date range, or a transaction ID, above.</div>'
    return _page("Look up a node's revenue or a single transaction", body, form_html)


def render_error_page(message, default_start="", default_end=""):
    form_html = _forms_html(start=default_start, end=default_end)
    body = f'<div class="error">{_e(message)}</div>'
    return _page("Something went wrong", body, form_html)


def ts_dt_safe(ts):
    if not ts:
        return ""
    from .mirror import ts_dt
    return ts_dt(ts).isoformat()
