"""Check the report SQL against independent Python calculations on the source
data, and check that the planted stories are found."""

from collections import defaultdict
from datetime import date

import duckdb
import pytest

from mock_server.generate import AS_OF


@pytest.fixture(scope="module")
def con(warehouse):
    c = duckdb.connect(str(warehouse["db"]), read_only=True)
    yield c
    c.close()


def d(s: str) -> date:
    return date.fromisoformat(s[:10])


def test_guards_pass(warehouse):
    assert warehouse["guards"] and all(g.rows == 0 for g in warehouse["guards"])


def test_csv_exports(warehouse):
    names = {p.name for p in (warehouse["out"]).glob("*.csv")}
    assert {"rpt_otd_monthly.csv", "rpt_job_cost_variance.csv", "rpt_wip_aging.csv",
            "rpt_inventory_turns.csv", "rpt_labor_efficiency_monthly.csv"} <= names


def test_otd_matches_python(con, tables):
    shipped = defaultdict(lambda: [0, None])
    for s in tables["ShipDtl"]:
        head = next(h for h in tables["ShipHead"] if h["PackNum"] == s["PackNum"])
        k = (s["OrderNum"], s["OrderLine"], s["OrderRelNum"])
        shipped[k][0] += s["OurInventoryShipQty"]
        sd = d(head["ShipDate"])
        shipped[k][1] = sd if shipped[k][1] is None else max(shipped[k][1], sd)
    by_month = defaultdict(lambda: [0, 0])
    for r in tables["OrderRel"]:
        req = d(r["ReqDate"])
        if req >= AS_OF:
            continue
        qty, last = shipped[(r["OrderNum"], r["OrderLine"], r["OrderRelNum"])]
        on_time = qty >= r["OurReqQty"] and last <= req
        m = req.replace(day=1)
        by_month[m][0] += 1
        by_month[m][1] += on_time
    for month, due, on_time in con.execute(
            "SELECT due_month, releases_due, releases_on_time FROM rpt_otd_monthly").fetchall():
        assert by_month[month] == [due, on_time], month


def test_summer_weld_shortage_shows_in_otd(con):
    rows = dict(con.execute("SELECT due_month, otd_pct FROM rpt_otd_monthly").fetchall())
    summer = [v for m, v in rows.items() if m.month in (6, 7, 8) and m.year == 2026]
    rest = [v for m, v in rows.items() if not (m.month in (6, 7, 8) and m.year == 2026)]
    assert sum(summer) / len(summer) < sum(rest) / len(rest) - 0.08


def test_tight_lead_time_customer_is_worst(con, tables):
    worst = con.execute("SELECT cust_num FROM rpt_otd_customer ORDER BY otd_pct LIMIT 1").fetchone()[0]
    assert worst == 5  # the customer that asks for one to two weeks on everything


def test_wip_is_every_open_released_job(con, tables):
    expected = {j["JobNum"] for j in tables["JobHead"]
                if j["JobReleased"] and not j["JobComplete"] and d(j["StartDate"]) < AS_OF}
    got = {r[0] for r in con.execute("SELECT job_num FROM rpt_wip_aging").fetchall()}
    assert got == expected


def test_stalled_jobs_found(con):
    rows = con.execute("SELECT comment, age_bucket FROM rpt_wip_aging WHERE stalled").fetchall()
    assert len(rows) == 4 and all(c == "On hold" and b == "Over 60 days" for c, b in rows)


def test_wip_value_matches_python(con, tables):
    job = next(r[0] for r in con.execute(
        "SELECT job_num FROM rpt_wip_aging ORDER BY wip_value DESC LIMIT 1").fetchall())
    labor = sum(r["LaborHrs"] * r["LaborRate"] + r["BurdenHrs"] * r["BurdenRate"]
                for r in tables["LaborDtl"] if r["JobNum"] == job)
    mtl = sum(t["TranQty"] * t["MtlUnitCost"] for t in tables["PartTran"]
              if t["JobNum"] == job and t["TranType"] == "STK-MTL")
    got = con.execute("SELECT wip_value FROM rpt_wip_aging WHERE job_num = ?", [job]).fetchone()[0]
    assert got == pytest.approx(labor + mtl, abs=0.02)


def test_cost_variance_adds_up(con):
    bad = con.execute("""
        SELECT count(*) FROM rpt_job_cost_variance
        WHERE abs(total_var - labor_burden_var - material_var) > 0.05
           OR abs(material_var - mtl_usage_var - mtl_price_var) > 0.05""").fetchone()[0]
    assert bad == 0


def test_bad_weld_standards_flagged(con, tables):
    planted = [p["PartNum"] for p in tables["Part"]
               if p["PartNum"].startswith("FRM") and not p["InActive"]][:3]
    flagged = {r[0] for r in con.execute(
        "SELECT part_num FROM rpt_cost_variance_part WHERE action = 'Review WELD standard'").fetchall()}
    assert set(planted) <= flagged


def test_steel_price_increase_shows_as_price_variance(con):
    before, after = con.execute("""
        SELECT sum(mtl_price_var) FILTER (WHERE start_date < DATE '2026-04-01'),
               sum(mtl_price_var) FILTER (WHERE start_date >= DATE '2026-04-01')
        FROM rpt_job_cost_variance""").fetchone()
    assert abs(before) < 1 and after > 10_000


def test_guard_scrap_flagged(con):
    rows = con.execute("""SELECT part_num FROM rpt_cost_variance_part
                          WHERE action = 'Review scrap on material'""").fetchall()
    assert rows and all(r[0].startswith("GRD") for r in rows)


def test_month_end_rebuild_ends_at_on_hand(con, tables):
    on_hand = {r["PartNum"]: r["OnHandQty"] for r in tables["PartWhse"]}
    rows = con.execute("""SELECT part_num, on_hand_qty FROM rpt_inventory_month_end
                          WHERE month_end = (SELECT max(month_end) FROM rpt_inventory_month_end)""")
    for part, qty in rows.fetchall():
        assert qty == pytest.approx(on_hand.get(part, 0.0), abs=1e-6), part


def test_slow_movers_found(con, tables):
    inactive = {p["PartNum"] for p in tables["Part"] if p["InActive"]}
    flagged = {r[0] for r in con.execute(
        "SELECT part_num FROM rpt_inventory_turns WHERE flag <> ''").fetchall()}
    assert inactive | {"RM-AL-090", "RM-SS-16GA"} <= flagged


def test_labor_efficiency_matches_python(con, tables):
    std = {(o["JobNum"], o["OprSeq"]): o["ProdStandard"] for o in tables["JobOper"]}
    earned = actual = 0.0
    for r in tables["LaborDtl"]:
        if r["ResourceGrpID"] == "WELD" and r["LaborType"] == "P" and r["ClockInDate"] >= "2026-07-01":
            earned += r["LaborQty"] * std[(r["JobNum"], r["OprSeq"])]
            actual += r["LaborHrs"]
    got = con.execute("""SELECT sum(earned_hrs) / sum(production_hrs) FROM rpt_labor_efficiency_monthly
                         WHERE resource_grp_id = 'WELD' AND month >= DATE '2026-07-01'""").fetchone()[0]
    assert got == pytest.approx(earned / actual, rel=1e-3)


def test_new_welder_ramps_up(con, tables):
    new = next(e["EmpID"] for e in tables["EmpBasic"] if e["HireDate"].startswith("2026-05"))
    first, last = con.execute("""
        SELECT sum(earned_hrs) FILTER (WHERE month < DATE '2026-08-01')
                 / sum(labor_hrs) FILTER (WHERE month < DATE '2026-08-01' AND labor_type = 'P'),
               sum(earned_hrs) FILTER (WHERE month >= DATE '2026-09-01')
                 / sum(labor_hrs) FILTER (WHERE month >= DATE '2026-09-01' AND labor_type = 'P')
        FROM rpt_labor_efficiency_detail WHERE emp_id = ?""", [new]).fetchone()
    assert last > first + 0.1


def test_html_report(warehouse, tmp_path):
    from epicor_toolkit.html_report import build_html

    page = build_html(warehouse["db"], tmp_path / "r.html", AS_OF).read_text()
    assert page.startswith("<!DOCTYPE html>") and page.count("<svg") == 3
    assert "On-time delivery by month" in page and "http" not in page.split("<body>")[1]
