"""Extract Epicor-style data into DuckDB.

Every source is landed as newline-delimited JSON first (``data/landing/``), then
loaded into a ``raw_*`` table. Landing the raw response makes a load easy to
audit and to replay without calling the API again.

Small master tables are reloaded in full each run. The two large history
tables (labor detail and part transactions) load incrementally: each run asks
only for rows on or after the last loaded date minus a lookback window, deletes
that window in DuckDB and inserts the fresh rows. Re-running is safe; it never
double counts.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import duckdb

from .client import EpicorClient, all_of, where

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Source:
    """One thing to extract: a business-object entity set or a BAQ."""

    name: str                       # raw table becomes raw_<name>
    kind: Literal["bo", "baq"]
    service: str                    # e.g. Erp.BO.PartSvc, or the BAQ ID
    entity_set: str | None = None   # BO only
    keys: Sequence[str] = ()        # stable sort for paging, and the row key
    incremental_on: str | None = None  # date column for incremental loads


SOURCES: tuple[Source, ...] = (
    Source("customers", "bo", "Erp.BO.CustomerSvc", "Customers", ("CustNum",)),
    Source("parts", "bo", "Erp.BO.PartSvc", "Parts", ("PartNum",)),
    Source("employees", "bo", "Erp.BO.EmpBasicSvc", "EmpBasics", ("EmpID",)),
    Source("resource_groups", "bo", "Erp.BO.ResourceGroupSvc", "ResourceGroups", ("ResourceGrpID",)),
    Source("jobs", "bo", "Erp.BO.JobEntrySvc", "JobEntries", ("JobNum",)),
    Source("sales_orders", "bo", "Erp.BO.SalesOrderSvc", "SalesOrders", ("OrderNum",)),
    Source("order_releases", "baq", "TK-OrderReleases", None,
           ("OrderHed_OrderNum", "OrderDtl_OrderLine", "OrderRel_OrderRelNum")),
    Source("job_demand", "baq", "TK-JobDemand", None, ("JobProd_JobNum",)),
    Source("job_operations", "baq", "TK-JobOperations", None,
           ("JobOper_JobNum", "JobOper_AssemblySeq", "JobOper_OprSeq")),
    Source("job_materials", "baq", "TK-JobMaterials", None,
           ("JobMtl_JobNum", "JobMtl_AssemblySeq", "JobMtl_MtlSeq")),
    Source("labor_detail", "baq", "TK-LaborDetail", None, ("LaborDtl_LaborDtlSeq",),
           incremental_on="LaborDtl_ClockInDate"),
    Source("shipments", "baq", "TK-Shipments", None, ("ShipHead_PackNum", "ShipDtl_PackLine")),
    Source("part_tran", "baq", "TK-PartTran", None, ("PartTran_TranNum",),
           incremental_on="PartTran_TranDate"),
    Source("on_hand", "baq", "TK-OnHand", None, ("PartWhse_PartNum", "PartWhse_WarehouseCode")),
)


@dataclass
class LoadResult:
    source: str
    mode: str
    rows: int
    requests: int
    retries: int
    pages: int
    since: str | None


ETL_DDL = """
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id VARCHAR, source VARCHAR, mode VARCHAR, since VARCHAR,
    rows_loaded BIGINT, requests INTEGER, retries INTEGER, pages INTEGER,
    started_at TIMESTAMP, finished_at TIMESTAMP
);
"""


def _table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    return bool(con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [table]
    ).fetchone()[0])


def _write_landing(rows: Iterable[dict], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, default=str))
            fh.write("\n")
            n += 1
    return n


def extract_all(client: EpicorClient, db_path: str | Path, landing_dir: str | Path,
                full: bool = False, lookback_days: int = 7,
                sources: Sequence[Source] = SOURCES) -> list[LoadResult]:
    """Extract every source into ``db_path``. Returns one result per source."""
    landing = Path(landing_dir)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    results: list[LoadResult] = []
    con = duckdb.connect(str(db_path))
    try:
        con.execute(ETL_DDL)
        for src in sources:
            results.append(_extract_one(client, con, src, landing, run_id, full, lookback_days))
    finally:
        con.close()
    return results


def _extract_one(client: EpicorClient, con: duckdb.DuckDBPyConnection, src: Source,
                 landing: Path, run_id: str, full: bool, lookback_days: int) -> LoadResult:
    table = f"raw_{src.name}"
    started = datetime.now(timezone.utc).replace(tzinfo=None)
    incremental = bool(src.incremental_on) and not full and _table_exists(con, table)
    since = None
    filt = None
    if incremental:
        watermark = con.execute(f"SELECT max({src.incremental_on}) FROM {table}").fetchone()[0]
        if watermark is not None:
            since_dt = (watermark if isinstance(watermark, datetime)
                        else datetime.fromisoformat(str(watermark))) - timedelta(days=lookback_days)
            since = since_dt.strftime("%Y-%m-%dT%H:%M:%S")
            filt = all_of(where(src.incremental_on, "ge", since_dt))
        else:
            incremental = False

    before = client.stats.snapshot()
    if src.kind == "bo":
        assert src.entity_set
        rows = client.get_entity_set(src.service, src.entity_set, filter=filt, orderby=src.keys)
    else:
        rows = client.get_baq(src.service, filter=filt, orderby=src.keys)
    path = landing / src.name / f"{run_id}.ndjson"
    n = _write_landing(rows, path)
    used = client.stats.since(before)

    scan = (f"read_json('{path.as_posix()}', format='newline_delimited', "
            f"sample_size=-1, timestampformat='%Y-%m-%dT%H:%M:%S')")
    meta = f"'{run_id}' AS _run_id, TIMESTAMP '{started:%Y-%m-%d %H:%M:%S}' AS _extracted_at"
    if incremental:
        con.execute("BEGIN")
        con.execute(f"DELETE FROM {table} WHERE {src.incremental_on} >= CAST(? AS TIMESTAMP)", [since])
        if n:
            con.execute(f"INSERT INTO {table} BY NAME SELECT *, {meta} FROM {scan}")
        con.execute("COMMIT")
        mode = "incremental"
    elif n:
        con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT *, {meta} FROM {scan}")
        mode = "full"
    else:
        mode = "full (no rows)"
        log.warning("%s returned no rows; keeping the existing table", src.name)

    finished = datetime.now(timezone.utc).replace(tzinfo=None)
    con.execute("INSERT INTO etl_runs VALUES (?,?,?,?,?,?,?,?,?,?)",
                [run_id, src.name, mode, since, n, used.requests, used.retries, used.pages,
                 started, finished])
    log.info("%-16s %-11s %7d rows  %3d requests  %d retries", src.name, mode, n,
             used.requests, used.retries)
    return LoadResult(src.name, mode, n, used.requests, used.retries, used.pages, since)
