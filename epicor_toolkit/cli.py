"""Command line: ``python -m epicor_toolkit <command>``.

  demo      start the mock server, extract everything, build reports and the HTML page
  extract   pull from a real (or mock) server set in EPICOR_* environment variables
  report    build report tables, CSVs and the HTML page from an existing warehouse
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from .client import EpicorClient, EpicorConfig, EpicorError
from .extract import extract_all
from .html_report import build_html
from .reports import GuardFailure, build_reports

ROOT = Path(__file__).resolve().parent.parent


def _report(db: Path, out: Path, as_of: date, grace: int) -> int:
    try:
        guards = build_reports(db, as_of, out / "reports", grace_days=grace)
    except GuardFailure as exc:
        logging.error("%s. Nothing was exported.", exc)
        return 2
    logging.info("guards passed: %s", ", ".join(g.name for g in guards))
    page = build_html(db, out / "plant_report.html", as_of)
    logging.info("wrote %s and %s", out / "reports", page)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from mock_server.generate import AS_OF
    from mock_server.server import MockKineticServer, ServerConfig

    db, landing, out = Path(args.db), Path(args.landing), Path(args.out)
    if db.exists():
        db.unlink()
    db.parent.mkdir(parents=True, exist_ok=True)
    with MockKineticServer(ServerConfig(fault_rate=args.fault_rate)) as srv:
        cfg = EpicorConfig(base_url=srv.base_url, company=srv.config.company,
                           api_key=srv.config.api_key, username=srv.config.username,
                           password=srv.config.password, page_size=1000,
                           backoff_base=0.05, backoff_max=1.0)
        client = EpicorClient(cfg)
        logging.info("mock server at %s (fault rate %.0f%%)", srv.base_url, args.fault_rate * 100)
        results = extract_all(client, db, landing, full=True)
        logging.info("extracted %d rows in %d requests, %d retries",
                     sum(r.rows for r in results), client.stats.requests, client.stats.retries)
    return _report(db, out, AS_OF, args.grace_days)


def cmd_extract(args: argparse.Namespace) -> int:
    try:
        client = EpicorClient(EpicorConfig.from_env())
        extract_all(client, args.db, args.landing, full=args.full, lookback_days=args.lookback_days)
    except EpicorError as exc:
        logging.error("%s", exc)
        return 1
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    return _report(Path(args.db), Path(args.out), as_of, args.grace_days)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="epicor_toolkit", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--db", default=str(ROOT / "data" / "warehouse.duckdb"))
        sp.add_argument("--landing", default=str(ROOT / "data" / "landing"))
        sp.add_argument("--out", default=str(ROOT / "output"))
        sp.add_argument("--grace-days", type=int, default=0,
                        help="days after the promise date that still count as on time")

    d = sub.add_parser("demo", help="run everything against the local mock server")
    common(d)
    d.add_argument("--fault-rate", type=float, default=0.05,
                   help="share of mock requests answered with 429/503, to exercise retries")
    d.set_defaults(func=cmd_demo)

    e = sub.add_parser("extract", help="extract from the server in EPICOR_* variables")
    common(e)
    e.add_argument("--full", action="store_true", help="reload incremental tables in full")
    e.add_argument("--lookback-days", type=int, default=7)
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("report", help="build reports from an existing warehouse")
    common(r)
    r.add_argument("--as-of", help="report date, YYYY-MM-DD (default today)")
    r.set_defaults(func=cmd_report)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
