"""Build the report tables in DuckDB and export them.

Runs ``sql/staging`` then ``sql/reports`` in file order, then the guard
queries in ``sql/guards``. If any guard returns rows, nothing is exported.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

log = logging.getLogger(__name__)
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


class GuardFailure(Exception):
    def __init__(self, failures: list["GuardResult"]):
        names = ", ".join(f"{g.name} ({g.rows} rows)" for g in failures)
        super().__init__(f"Report guards failed: {names}")
        self.failures = failures


@dataclass
class GuardResult:
    name: str
    description: str
    rows: int


def _run_folder(con: duckdb.DuckDBPyConnection, folder: Path) -> None:
    for path in sorted(folder.glob("*.sql")):
        log.info("running %s", path.relative_to(SQL_DIR))
        try:
            con.execute(path.read_text(encoding="utf-8"))
        except duckdb.Error as exc:
            raise RuntimeError(f"{path.name}: {exc}") from exc


def parse_guards(text: str) -> list[tuple[str, str, str]]:
    """Split a guards file into (name, description, query) on ``-- name:`` lines."""
    out = []
    for block in re.split(r"^-- name:", text, flags=re.M)[1:]:
        lines = block.strip().splitlines()
        name = lines[0].strip()
        desc = " ".join(l[2:].strip() for l in lines[1:] if l.startswith("--"))
        query = "\n".join(l for l in lines[1:] if not l.startswith("--")).strip().rstrip(";")
        out.append((name, desc, query))
    return out


def run_guards(con: duckdb.DuckDBPyConnection) -> list[GuardResult]:
    results = []
    for path in sorted((SQL_DIR / "guards").glob("*.sql")):
        for name, desc, query in parse_guards(path.read_text(encoding="utf-8")):
            n = con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]
            results.append(GuardResult(name, desc, n))
    return results


def build_reports(db_path: str | Path, as_of: date, out_dir: str | Path | None = None,
                  grace_days: int = 0) -> list[GuardResult]:
    """Build every rpt_* table, check the guards, and export CSVs to ``out_dir``."""
    con = duckdb.connect(str(db_path))
    try:
        con.execute(f"SET VARIABLE as_of = DATE '{as_of.isoformat()}'")
        con.execute(f"SET VARIABLE otd_grace_days = {int(grace_days)}")
        _run_folder(con, SQL_DIR / "staging")
        _run_folder(con, SQL_DIR / "reports")
        guards = run_guards(con)
        failed = [g for g in guards if g.rows]
        if failed:
            raise GuardFailure(failed)
        if out_dir is not None:
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            tables = [r[0] for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_name LIKE 'rpt_%' ORDER BY 1").fetchall()]
            for t in tables:
                if t in ("rpt_labor_efficiency_detail", "rpt_inventory_month_end"):
                    continue  # working tables, too detailed to export
                con.execute(f"COPY {t} TO '{(out / (t + '.csv')).as_posix()}' (HEADER)")
        return guards
    finally:
        con.close()
