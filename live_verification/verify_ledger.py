"""Live end-to-end verification of the daily ledger report.

Generates a set of reports for random nodes and date ranges using the real
CLI, then checks every number in them against an independent recomputation
from the public mirror node (reference.py - shares no code with the tool).

    python live_verification/verify_ledger.py                  # default seed: same cases every time
    python live_verification/verify_ledger.py --seed 7 --cases 10
    python live_verification/verify_ledger.py --case 0.0.4:2026-08-16:2026-08-19

Repeatable: cases are drawn from a seeded random generator over a fixed date
window (--anchor, default 2026-12-01), so the same seed always picks the same
nodes and dates - re-run it after any change to the tool and compare.
Exits 0 if every check passed, 1 otherwise. Results (each report's CSV, HTML,
console log, plus summary.md/summary.json) go to
live_verification/results/<timestamp>_seed<seed>/.

This talks to the live mainnet mirror node, so it is deliberately NOT part
of the offline unit tests in tests/.
"""
import argparse
import json
import random
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import reference as ref

HERE = Path(__file__).resolve().parent
TINYBARS = Decimal(100_000_000)
DEFAULT_SEED = 20261208
DEFAULT_ANCHOR = "2026-12-01"

# Always-run cases: days where something real went wrong, or a boundary.
REGRESSION_CASES = [
    # Swirlds moved its whole balance out on 08-17 (Arlan's feedback) - big outgoing day.
    ("0.0.4", "2026-08-16", "2026-08-19", "large outgoing transfer (Arlan's 08-17)"),
    # Regime B cutover (first daily fee payout) on 2026-02-19 - fee model changes mid-range.
    ("0.0.3", "2026-02-18", "2026-02-21", "regime B cutover"),
    # Month and quarter boundary.
    ("0.0.7", "2026-06-30", "2026-07-02", "month/quarter boundary"),
]

HEADERS = ["Date (UTC)", "Net (HBAR)", "HBAR Price (USD)", "Daily Income (USD)",
           "Incoming (HBAR)", "Outgoing (HBAR)", "Balance (HBAR)"]
NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


# ----------------------------------------------------------------- case selection

def pick_cases(seed, count, anchor, lookback_days, max_days, nodes):
    rng = random.Random(seed)
    anchor_day = date.fromisoformat(anchor)
    cases = []
    for _ in range(count):
        node = rng.choice(nodes)
        length = rng.randint(1, max_days)
        start = anchor_day - timedelta(days=rng.randint(length, lookback_days))
        end = start + timedelta(days=length)
        cases.append((node, start.isoformat(), end.isoformat(), f"random (seed {seed})"))
    return cases


# ----------------------------------------------------------------- running the tool

def run_tool(node, start, end, case_dir, cache_file, label):
    csv_path = case_dir / f"{label}.csv"
    cmd = [
        sys.executable, str(HERE / "run_tool.py"),
        "--cache-file", str(cache_file), "--reports-dir", str(case_dir / f"{label}_reports"),
        "--", "--node-account", node, "--start", start, "--end", end, "--no-open", "--csv", str(csv_path),
    ]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = time.time() - t0
    (case_dir / f"{label}.log").write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8")
    html_files = list((case_dir / f"{label}_reports").glob("*.html"))
    return {
        "returncode": proc.returncode,
        "elapsed": elapsed,
        "retries": proc.stderr.count("retrying"),
        "csv_path": csv_path if csv_path.exists() else None,
        "html_path": html_files[0] if html_files else None,
        "stderr_tail": proc.stderr.strip().splitlines()[-3:],
    }


def read_text_raw(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def parse_csv(text):
    import csv
    import io
    return list(csv.reader(io.StringIO(text)))


def parse_html_table(html):
    m = re.search(r'<table class="ledger">(.*?)</table>', html, re.S)
    if not m:
        return None
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
        rows.append(cells)
    return rows


def embedded_export(html):
    m = re.search(r'<script type="application/json" id="ledger-export">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</")) if m else None


def tb(hbar_text):
    return int(Decimal(hbar_text) * TINYBARS)


# ----------------------------------------------------------------- checks

class Checker:
    def __init__(self):
        self.failures = []
        self.passed = 0

    def check(self, ok, what):
        if ok:
            self.passed += 1
        else:
            self.failures.append(what)
        return ok


def verify_case(node, start, end, note, out_dir, index):
    case_dir = out_dir / f"{index:02d}_{node}_{start}_{end}"
    case_dir.mkdir(parents=True)
    c = Checker()
    info = {"node": node, "start": start, "end": end, "note": note}

    # 1. The tool, cold (empty cache), then warm (same cache) - must agree exactly.
    cache_file = case_dir / "cache.sqlite"
    cold = run_tool(node, start, end, case_dir, cache_file, "cold")
    warm = run_tool(node, start, end, case_dir, cache_file, "warm")
    info.update(cold_seconds=round(cold["elapsed"], 1), warm_seconds=round(warm["elapsed"], 1),
                tool_retries=cold["retries"] + warm["retries"])
    if not c.check(cold["returncode"] == 0 and cold["csv_path"], f"tool run failed: {cold['stderr_tail']}"):
        return finish(info, c)
    c.check(warm["returncode"] == 0 and warm["csv_path"], f"warm (cached) run failed: {warm['stderr_tail']}")
    c.check(cache_file.exists(), "tool did not use the isolated cache file")
    csv_text = read_text_raw(cold["csv_path"])
    if warm["csv_path"]:
        c.check(read_text_raw(warm["csv_path"]) == csv_text, "cached re-run produced a different CSV")

    # 2. Output formats agree with each other and are spreadsheet-clean.
    table = parse_csv(csv_text)
    days = list(ref.days_between(start, end))
    c.check(table[0] == HEADERS, f"CSV headers {table[0]}")
    c.check(len(table) == len(days) + 2, f"CSV has {len(table) - 2} day rows, expected {len(days)}")
    body, total = table[1:-1], table[-1]
    c.check(total[0] == "Total", "last CSV row is not Total")
    for row in table[1:]:
        for cell in row[1:]:
            c.check(cell == "" or NUMBER.match(cell), f"non-numeric CSV cell {cell!r} in {row[0]}")
    html = cold["html_path"].read_text(encoding="utf-8") if cold["html_path"] else ""
    c.check(parse_html_table(html) == table, "HTML ledger table differs from the CSV")
    export = embedded_export(html)
    c.check(export is not None and export["csv"] == csv_text, "HTML 'Download CSV' data differs from the CSV file")
    c.check(export is not None and [r.split("\t") for r in export["tsv"].strip("\r\n").split("\r\n")] == table,
            "HTML 'Copy table' data differs from the CSV")

    # 3. Independent recomputation.
    t0 = time.time()
    flows = ref.daily_flows(node, days)
    balance_days = [days[0] - timedelta(days=1)] + days
    balances = {d: ref.close_balance(node, d) for d in balance_days}
    prices = {d: ref.day_close_price(d) for d in days}
    info["reference_seconds"] = round(time.time() - t0, 1)
    info["transactions_scanned"] = sum(f["transactions"] for f in flows.values())

    sums = {"net": 0, "inc": 0, "out": 0, "usd": Decimal(0)}
    for (prev, day), row in zip(zip(balance_days, days), body):
        d = day.isoformat()
        c.check(row[0] == d, f"row date {row[0]} != {d}")
        net, price, income, inc, out, bal = tb(row[1]), row[2], row[3], tb(row[4]), tb(row[5]), row[6]
        f = flows[day]
        ref_net = f["incoming"] - f["outgoing"]
        c.check(inc == f["incoming"], f"{d} incoming {inc} != reference {f['incoming']} (diff {inc - f['incoming']})")
        c.check(out == f["outgoing"], f"{d} outgoing {out} != reference {f['outgoing']} (diff {out - f['outgoing']})")
        c.check(net == ref_net, f"{d} net {net} != reference {ref_net}")
        c.check(net == inc - out, f"{d} net != incoming - outgoing")
        c.check(bal != "" and tb(bal) == balances[day], f"{d} balance {bal} != reference {balances[day]}")
        c.check(balances[day] - balances[prev] == ref_net,
                f"{d} reference itself inconsistent: balance change {balances[day] - balances[prev]} != flows {ref_net}")
        c.check(price == f"{prices[day]:.5f}", f"{d} price {price} != reference {prices[day]:.5f}")
        ref_usd = Decimal(ref_net) / TINYBARS * Decimal(repr(prices[day]))
        c.check(income != "" and abs(Decimal(income) - ref_usd) <= Decimal("0.0051"),
                f"{d} daily income {income} != reference {ref_usd:.4f}")
        sums["net"] += net
        sums["inc"] += inc
        sums["out"] += out
        sums["usd"] += ref_usd
    c.check(tb(total[1]) == sums["net"], "Total net != sum of days")
    c.check(tb(total[4]) == sums["inc"], "Total incoming != sum of days")
    c.check(tb(total[5]) == sums["out"], "Total outgoing != sum of days")
    c.check(total[3] != "" and abs(Decimal(total[3]) - sums["usd"]) <= Decimal("0.0051"),
            f"Total income {total[3]} != reference {sums['usd']:.4f}")
    return finish(info, c)


def finish(info, c):
    info["checks_passed"] = c.passed
    info["failures"] = c.failures
    info["ok"] = not c.failures
    return info


# ----------------------------------------------------------------- reporting

def write_summary(out_dir, results, args, started):
    (out_dir / "summary.json").write_text(json.dumps(
        {"seed": args.seed, "anchor": args.anchor, "started": started, "results": results}, indent=2),
        encoding="utf-8")
    lines = [
        f"# Ledger live verification - {started}",
        "",
        f"Seed {args.seed}, anchor {args.anchor}, mirror node {ref.MIRROR}",
        "",
        "| # | Node | Range (end exclusive) | Why | Checks | Txs scanned (reference) | Tool cold/warm s | Tool retries | Result |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        lines.append(
            f"| {i} | {r['node']} | {r['start']} to {r['end']} | {r['note']} | {r['checks_passed']} | "
            f"{r.get('transactions_scanned', '-')} | {r.get('cold_seconds', '-')}/{r.get('warm_seconds', '-')} | "
            f"{r.get('tool_retries', '-')} | {'PASS' if r['ok'] else 'FAIL'} |"
        )
    failed = [r for r in results if not r["ok"]]
    lines += ["", f"**{len(results) - len(failed)}/{len(results)} cases passed.**", ""]
    for r in failed:
        lines.append(f"## FAIL {r['node']} {r['start']} to {r['end']}")
        lines += [f"- {f}" for f in r["failures"][:50]]
        lines.append("")
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--cases", type=int, default=6, help="number of random cases (default 6)")
    p.add_argument("--max-days", type=int, default=3, help="longest random range, in days (default 3)")
    p.add_argument("--anchor", default=DEFAULT_ANCHOR,
                   help="random ranges end on or before this date (fixed, so a seed always means the same cases)")
    p.add_argument("--lookback-days", type=int, default=365)
    p.add_argument("--no-regression", action="store_true", help="skip the fixed regression cases")
    p.add_argument("--case", action="append", default=[], metavar="NODE:START:END",
                   help="run a specific case (repeatable); skips the random ones")
    args = p.parse_args()

    if args.case:
        cases = [tuple(s.split(":")) + ("requested",) for s in args.case]
    else:
        nodes = ref.node_accounts()
        cases = ([] if args.no_regression else list(REGRESSION_CASES)) + pick_cases(
            args.seed, args.cases, args.anchor, args.lookback_days, args.max_days, nodes)

    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    out_dir = HERE / "results" / f"{started}_seed{args.seed}"
    out_dir.mkdir(parents=True)
    print(f"{len(cases)} case(s); results in {out_dir}")

    results = []
    for i, (node, start, end, note) in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {node} {start} to {end} ({note}) ...", flush=True)
        try:
            r = verify_case(node, start, end, note, out_dir, i)
        except Exception as exc:  # noqa: BLE001 - one broken case shouldn't hide the rest
            r = {"node": node, "start": start, "end": end, "note": note, "ok": False,
                 "checks_passed": 0, "failures": [f"verifier error: {exc!r}"]}
        results.append(r)
        status = "PASS" if r["ok"] else f"FAIL ({len(r['failures'])} problem(s): {r['failures'][0]})"
        print(f"    {status} - {r['checks_passed']} checks, "
              f"{r.get('transactions_scanned', '?')} transactions re-scanned", flush=True)
        write_summary(out_dir, results, args, started)

    failed = sum(not r["ok"] for r in results)
    print(f"\n{len(results) - failed}/{len(results)} cases passed. Summary: {out_dir / 'summary.md'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
