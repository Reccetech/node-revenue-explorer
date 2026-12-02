"""node-revenue-explorer command line entry point.

Examples
  python run.py --node-account 0.0.3
  python run.py --node-account 0.0.3 --start 2026-01-01 --end 2026-11-01
  python run.py --transaction-id 0.0.3-1700000000-123456789
  python run.py --node-account 0.0.3 --check-eligibility
  python run.py --resolve-boundaries
  python run.py --dashboard
  python run.py --serve
"""
import argparse
import re
import sys
import webbrowser
from datetime import date as date_cls
from datetime import timedelta
from pathlib import Path

from . import boundaries, mirror, webapp
from .cache import PROJECT_ROOT
from .classify import CATEGORY, TINYBARS_PER_HBAR
from .csv_report import write_csv
from .dashboard import gather_coverage, gather_embedded_rows, render_dashboard
from .html_report import render_date_range_report, render_transaction_report
from .income import default_date_range, income_by_day, lookup_transaction, summarize_by_category
from .nodes import check_eligibility, node_directory

REPORTS_DIR = PROJECT_ROOT / "reports"  # anchored, so running from another directory still works


def _safe_filename(text):
    return re.sub(r"[^A-Za-z0-9._-]", "_", text)


def _write_and_open(html_text, filename, no_open):
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / filename
    path.write_text(html_text, encoding="utf-8")
    mirror.log(f"Wrote {path.resolve().as_uri()}")
    if not no_open:
        webbrowser.open(path.resolve().as_uri())
    return path


def _resolve_cutover(args):
    if args.cutover_timestamp:
        return args.cutover_timestamp
    if args.live_cutover:
        first = boundaries.first_tx(boundaries.FEE_COLLECTION, "credit")
        cutover = first["consensus_timestamp"] if first else None
        mirror.log(f"Resolved regime B start live: {cutover}")
        return cutover
    mirror.log(f"Using known regime B cutover: {boundaries.KNOWN_REGIME_B_CUTOVER} (pass --live-cutover to re-resolve)")
    return boundaries.KNOWN_REGIME_B_CUTOVER


def run_date_range(args):
    start = args.start or default_date_range()[0]
    end = args.end or default_date_range()[1]
    cutover = _resolve_cutover(args)

    totals, scanned = income_by_day(
        args.node_account, start, end, cutover,
        basis=args.basis, split_rewards=args.split_rewards, earned_window_h=args.earned_window_hours,
        max_workers=args.max_workers, show_progress=not args.no_progress,
        # The cache only holds the canonical view; a custom cutover always fetches live.
        use_cache=cutover == boundaries.KNOWN_REGIME_B_CUTOVER,
    )
    category_totals = summarize_by_category(totals)
    usd_rate = mirror.exchange_rate()
    _print_summary(args.node_account, start, end, category_totals, usd_rate)

    warnings = []
    if any(stream == "fees_and_rewards_combined" for (_, stream) in totals):
        warnings.append(
            "Some credits debited both 0.0.802 and 0.0.801 in the same transaction "
            "(fees_and_rewards_combined). This is not expected under the current design "
            "and needs manual review."
        )

    html_text = render_date_range_report(
        args.node_account, start, end, args.basis, mirror.MIRROR,
        totals, category_totals, scanned, cutover, warnings, usd_rate=usd_rate,
    )
    filename = f"{_safe_filename(args.node_account)}_{start}_{end}.html"
    _write_and_open(html_text, filename, args.no_open)

    if args.csv:
        write_csv(totals, args.csv)
        mirror.log(f"Wrote {args.csv}")


def _print_summary(node_account, start, end, category_totals, usd_rate):
    def fmt(tb):
        hbar = f"{tb / TINYBARS_PER_HBAR:,.2f} HBAR"
        return f"{hbar} (~${tb / TINYBARS_PER_HBAR * usd_rate['usd_per_hbar']:,.2f})" if usd_rate else hbar

    fee = category_totals.get("fee_revenue", 0)
    reward = category_totals.get("network_reward", 0)
    print(f"{node_account} {start} to {end} (end exclusive): node income {fmt(fee + reward)}")
    print(f"  fee revenue {fmt(fee)}; network reward {fmt(reward)}; "
          f"staking reward {fmt(category_totals.get('staking_reward', 0))}")
    if usd_rate:
        print(f"  USD at Hedera's on-chain exchange rate, ${usd_rate['usd_per_hbar']:.5f}/HBAR as of {usd_rate['as_of']}")


def run_dashboard(args):
    directory = node_directory()  # fetched live each run, per PRD - never a stale cached list
    cutover = _resolve_cutover(args)
    if cutover == boundaries.KNOWN_REGIME_B_CUTOVER:
        rows, coverage = gather_embedded_rows(), gather_coverage()
    else:
        # Cached rows were classified with the known cutover; with an override
        # the dashboard must fetch everything live instead.
        rows, coverage = [], {}
    rate = mirror.exchange_rate()
    defaults = {}
    if args.node_account:
        defaults["node"] = args.node_account
    if args.start and args.end:
        # The CLI's --end is exclusive; the dashboard's "Through" field is inclusive.
        defaults["start"] = args.start
        defaults["through"] = (date_cls.fromisoformat(args.end) - timedelta(days=1)).isoformat()
    html_text = render_dashboard(
        rows, cutover, mirror.MIRROR, directory,
        coverage=coverage, exchange_rate=rate["raw"] if rate else None, defaults=defaults,
    )
    _write_and_open(html_text, "dashboard.html", args.no_open)


def run_transaction_lookup(args):
    cutover = _resolve_cutover(args)
    tx, results, related = lookup_transaction(args.transaction_id, cutover)

    if tx is None:
        print(f"Transaction {args.transaction_id} not found on {mirror.MIRROR}")
        html_text = render_transaction_report(args.transaction_id, mirror.MIRROR, None, [], False, [])
    elif not related:
        print("Transaction not related to Node Revenue")
        html_text = render_transaction_report(args.transaction_id, mirror.MIRROR, tx, results, related, [])
    else:
        for r in results:
            for stream, amount in r["parts"]:
                category = CATEGORY[stream]
                note = "" if category in ("fee_revenue", "network_reward") else f" ({category}, not node income)"
                print(f"{r['node_account']}: {stream} = {amount} tinybars{note}")
        html_text = render_transaction_report(args.transaction_id, mirror.MIRROR, tx, results, related, [])

    filename = f"tx_{_safe_filename(args.transaction_id)}.html"
    _write_and_open(html_text, filename, args.no_open)


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--node-account", help="consensus node account, e.g. 0.0.3")
    p.add_argument("--transaction-id", help="a transaction ID to classify, e.g. 0.0.3-1700000000-123456789")
    p.add_argument("--start", help="UTC start date YYYY-MM-DD (inclusive). Defaults to 365 days ago.")
    p.add_argument("--end", help="UTC end date YYYY-MM-DD (exclusive). Defaults to today.")
    p.add_argument("--csv", help="also write daily totals to this CSV file")
    p.add_argument("--no-open", action="store_true", help="do not open the HTML report in a browser")
    p.add_argument(
        "--basis", choices=["paid", "earned"], default="paid",
        help="date period payouts by payment day (paid) or by the period they cover (earned)",
    )
    p.add_argument("--earned-window-hours", type=int, default=1)
    p.add_argument("--split-rewards", action="store_true", help="estimate consensus vs. block node reward split")
    p.add_argument("--cutover-timestamp", help="override the regime B start (seconds.nanos)")
    p.add_argument(
        "--live-cutover", action="store_true",
        help="re-resolve the regime B cutover against the live mirror node instead of using the known cached value",
    )
    p.add_argument("--sleep", type=float, default=0.0, help="pause between API calls, seconds")
    p.add_argument(
        "--max-workers", type=int, default=20,
        help=(
            "concurrent connections for any live fetch beyond the local cache "
            "(default 20 - live-benchmarked against the public mirror node: zero retries/errors "
            "up to 75 concurrent connections, diminishing returns past ~20-30)"
        ),
    )
    p.add_argument(
        "--no-progress", action="store_true",
        help="suppress the progress bar for live fetches",
    )
    p.add_argument("--check-eligibility", action="store_true")
    p.add_argument("--resolve-boundaries", action="store_true")
    p.add_argument(
        "--serve", action="store_true",
        help=(
            "start a local web dashboard (127.0.0.1 only) with input forms, instead of a one-shot "
            "report. Run this yourself, directly in your own terminal - do not ask an AI agent to "
            "run it for you (see README)."
        ),
    )
    p.add_argument("--port", type=int, default=webapp.DEFAULT_PORT, help="port for --serve (default 8765)")
    p.add_argument(
        "--dashboard", action="store_true",
        help=(
            "write a single self-contained dashboard.html with input forms, backed by embedded data "
            "plus direct-from-browser live lookups - no server process, safe for an AI agent to run "
            "on your behalf"
        ),
    )
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    mirror.SLEEP = args.sleep
    mirror.configure_pool(args.max_workers)

    if args.serve:
        webapp.serve(port=args.port, open_browser=not args.no_open)
        return 0

    if args.dashboard:
        run_dashboard(args)
        return 0

    did_something = False

    try:
        if args.resolve_boundaries:
            result = boundaries.resolve_boundaries()
            for key, value in result.items():
                print(f"{key}: {value}")
            did_something = True

        if args.check_eligibility:
            if not args.node_account:
                parser.error("--check-eligibility needs --node-account")
            check_eligibility(args.node_account)
            did_something = True

        if args.transaction_id:
            run_transaction_lookup(args)
            did_something = True
        elif args.node_account:
            # A bare --check-eligibility/--resolve-boundaries diagnostic shouldn't also
            # silently trigger an expensive full date-range scan; an explicit --start/--end
            # means the operator wants the report too, even alongside a diagnostic flag.
            ran_diagnostic_only = (args.check_eligibility or args.resolve_boundaries) and not (args.start or args.end)
            if not ran_diagnostic_only:
                run_date_range(args)
                did_something = True
    except RuntimeError as exc:
        # api_get raises RuntimeError only after exhausting its own retries/backoff —
        # a real failure to reach the mirror node, not a bug. Don't show a Python
        # traceback to a non-technical operator; give them something actionable.
        print(f"Could not reach the mirror node after retrying: {exc}", file=sys.stderr)
        print("Try again, pass --sleep 0.5 to slow down requests, or point MIRROR_URL at a different mirror node.", file=sys.stderr)
        return 1

    if not did_something:
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
