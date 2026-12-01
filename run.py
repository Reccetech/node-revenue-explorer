#!/usr/bin/env python3
"""Entry point: adds src/ to the path so node_revenue_explorer can be imported
without installing the package. Run this file directly, e.g.:

    python run.py --node-account 0.0.3
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from node_revenue_explorer.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
