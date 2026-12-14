import duckdb

from epicor_toolkit.extract import SOURCES, extract_all
from mock_server.generate import AS_OF
from mock_server.server import MockKineticServer, ServerConfig

from .conftest import make_client

EXPECTED_TABLE = {"customers": "Customer", "parts": "Part", "employees": "EmpBasic",
                  "resource_groups": "ResourceGroup", "jobs": "JobHead", "sales_orders": "OrderHed",
                  "order_releases": "OrderRel", "job_demand": "JobProd",
                  "job_operations": "JobOper", "job_materials": "JobMtl",
                  "labor_detail": "LaborDtl", "shipments": "ShipDtl", "part_tran": "PartTran",
                  "on_hand": "PartWhse"}


def test_full_extract_loads_every_row(warehouse, tables):
    con = duckdb.connect(str(warehouse["db"]), read_only=True)
    for src in SOURCES:
        n = con.execute(f"SELECT count(*) FROM raw_{src.name}").fetchone()[0]
        assert n == len(tables[EXPECTED_TABLE[src.name]]), src.name
    assert warehouse["client"].stats.retries > 0  # faults were injected and survived


def test_incremental_is_idempotent_and_picks_up_new_rows(tmp_path):
    from mock_server.generate import generate

    data = generate()
    with MockKineticServer(ServerConfig(), tables=data) as srv:
        client = make_client(srv)
        db = tmp_path / "w.duckdb"
        extract_all(client, db, tmp_path / "landing")
        extract_all(client, db, tmp_path / "landing")  # nothing new: same counts
        con = duckdb.connect(str(db))
        assert con.execute("SELECT count(*) FROM raw_labor_detail").fetchone()[0] == len(data["LaborDtl"])
        modes = dict(con.execute(
            "SELECT source, mode FROM etl_runs QUALIFY row_number() OVER "
            "(PARTITION BY source ORDER BY started_at DESC) = 1").fetchall())
        assert modes["labor_detail"] == "incremental" and modes["parts"] == "full"
        con.close()

        # a new labor entry and a correction to an old one inside the lookback window
        new = dict(data["LaborDtl"][-1], LaborDtlSeq=10_000_000,
                   ClockInDate=AS_OF.strftime("%Y-%m-%dT00:00:00"))
        data["LaborDtl"].append(new)
        recent = max(data["LaborDtl"][:-1], key=lambda r: r["ClockInDate"])
        recent["LaborHrs"] = 99.0
        srv.state.baq_cache.clear()
        extract_all(client, db, tmp_path / "landing", lookback_days=7)

    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT count(*) FROM raw_labor_detail").fetchone()[0] == len(data["LaborDtl"])
    assert con.execute("SELECT LaborDtl_LaborHrs FROM raw_labor_detail WHERE LaborDtl_LaborDtlSeq = ?",
                       [recent["LaborDtlSeq"]]).fetchone()[0] == 99.0
    dupes = con.execute("SELECT count(*) - count(DISTINCT LaborDtl_LaborDtlSeq) "
                        "FROM raw_labor_detail").fetchone()[0]
    assert dupes == 0
