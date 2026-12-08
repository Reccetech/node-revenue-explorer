"""Local-only web server so the HTML dashboard can take input itself.

Binds to 127.0.0.1 only and is never exposed externally - this is still a
local, run-it-yourself tool (PRD section 2 non-goals rule out a hosted web
service), it just lets a browser tab be the input form instead of the
command line. Because pages are served from http://127.0.0.1 rather than
opened as a file:// static page, plain HTML GET forms work with no CORS or
mixed-content issues - see PRD section 4 for why a pure client-side browser
tool was ruled out originally; a same-origin local server sidesteps that.

Each request runs the same cache/live-fetch pipeline the CLI uses
(income.income_by_day / income.lookup_transaction), so a request that needs
data beyond the local cache will make the browser wait while it live-fetches
- progress is printed to the terminal the server was started from, same as
the CLI.
"""
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from . import boundaries, html_report, mirror
from .income import default_date_range, income_by_day, lookup_transaction
from .ledger import build_ledger

DEFAULT_PORT = 8765


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        mirror.log("  " + (fmt % args))

    def do_GET(self):
        parsed = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        default_start, default_end = default_date_range()
        try:
            if parsed.path == "/report":
                html_text = self._handle_report(params)
            elif parsed.path == "/transaction":
                html_text = self._handle_transaction(params)
            else:
                html_text = html_report.render_home_page(default_start, default_end)
        except Exception as exc:  # noqa: BLE001 - show the error in-page, never crash the server
            html_text = html_report.render_error_page(str(exc), default_start, default_end)
        self._respond(html_text)

    def _respond(self, html_text):
        body = html_text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_report(self, params):
        node_account = (params.get("node") or "").strip()
        if not node_account:
            raise ValueError("Enter a node account, e.g. 0.0.3")
        default_start, default_end = default_date_range()
        start = params.get("start") or default_start
        end = params.get("end") or default_end
        basis = params.get("basis") or "paid"
        cutover = boundaries.KNOWN_REGIME_B_CUTOVER

        totals, scanned = income_by_day(node_account, start, end, cutover, basis=basis)
        rows, total = build_ledger(node_account, start, end, totals)
        warnings = []
        if any(stream == "fees_and_rewards_combined" for (_, stream) in totals):
            warnings.append(
                "Some credits debited both 0.0.802 and 0.0.801 in the same transaction "
                "(fees_and_rewards_combined). This is not expected under the current design "
                "and needs manual review."
            )
        return html_report.render_date_range_report(
            node_account, start, end, basis, mirror.MIRROR, rows, total, scanned, cutover, warnings,
            form_defaults={"node": node_account, "start": start, "end": end, "basis": basis},
        )

    def _handle_transaction(self, params):
        tx_id = (params.get("tx") or "").strip()
        if not tx_id:
            raise ValueError("Enter a transaction ID")
        cutover = boundaries.KNOWN_REGIME_B_CUTOVER
        tx, results, related = lookup_transaction(tx_id, cutover)
        return html_report.render_transaction_report(
            tx_id, mirror.MIRROR, tx, results, related, [], form_defaults={"tx": tx_id},
        )


def serve(port=DEFAULT_PORT, open_browser=True):
    server = HTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    mirror.log(f"Serving node-revenue-explorer at {url} (Ctrl+C to stop)")
    mirror.log(
        "If an AI agent ran this command for you and the URL above doesn't load, "
        "run `python run.py --serve` yourself in a terminal you control instead - "
        "some agent environments can't reach their own 127.0.0.1 from your browser."
    )
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(file=sys.stderr)
        mirror.log("Stopping.")
    finally:
        server.server_close()
