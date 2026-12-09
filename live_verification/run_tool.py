"""Run the real node-revenue-explorer CLI, but with its cache and reports
pointed at a throwaway folder.

    python live_verification/run_tool.py --cache-file X.sqlite --reports-dir DIR -- <normal CLI args>

The verification must exercise the same code path a council member runs
(`python run.py ...`), but it must not read from or write to the user's own
.cache/ (a stale or already-wrong cache would hide a bug - and a test
shouldn't change what the user's next real run sees). Everything after "--"
goes to cli.main() unchanged.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from node_revenue_explorer import cache, cli  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cache-file", required=True)
    p.add_argument("--reports-dir", required=True)
    args, rest = p.parse_known_args()
    if rest and rest[0] == "--":
        rest = rest[1:]
    # build_ledger/outgoing_by_day read cache.DEFAULT_CACHE_PATH at call time,
    # and cli writes reports to cli.REPORTS_DIR - redirect both.
    cache.DEFAULT_CACHE_PATH = Path(args.cache_file)
    cli.REPORTS_DIR = Path(args.reports_dir)
    return cli.main(rest)


if __name__ == "__main__":
    sys.exit(main())
