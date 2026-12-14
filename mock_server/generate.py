"""Generate fictional manufacturing data for the mock Epicor-style server.

"Bramblewood Fabrication" is a made-up metal fabrication job shop. Everything
here (customers, parts, people, prices) comes from a fixed random seed.

The output is a dict of tables named after the Epicor Kinetic tables they
imitate (Part, JobHead, JobOper, LaborDtl, PartTran, ...), each a list of row
dicts using Kinetic-style field names. The server decides which tables are
served as business-object entity sets and which as BAQ results.

A few stories are planted on purpose so the reports have something to find:

* The weld cell was short a welder from June to August 2026, so on-time
  delivery dips in those months.
* Three frame weldments carry weld standards that are too low, so their jobs
  run over on labor every time.
* Steel went up about 9% in April 2026, so material variance turns unfavorable.
* A welder hired in May 2026 ramps up over a few months.
* Aluminum sheet was overbought for one low-volume part, a stainless sheet
  has sat unused, and two finished parts have not moved in a year, so they
  show up as slow movers.
* Four jobs stalled partway through and sit in WIP for months.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

SEED = 20261214
COMPANY = "BWF"
START = date(2025, 10, 1)
AS_OF = date(2026, 12, 1)  # data is complete through Nov 30, 2026
STEEL_INCREASE_ON = date(2026, 4, 1)
STEEL_INCREASE = 1.09
WELD_SHORT_FROM, WELD_SHORT_TO = date(2026, 6, 1), date(2026, 8, 31)
NEW_WELDER_HIRED = date(2026, 5, 18)

RESOURCE_GROUPS = {
    # id: (description, labor rate, burden rate, typical actual/standard ratio)
    "SAW": ("Saw cutting", 28.0, 22.0, 1.00),
    "LASER": ("Fiber laser", 32.0, 65.0, 0.97),
    "BRAKE": ("Press brake", 30.0, 35.0, 1.02),
    "WELD": ("Weld cell", 34.0, 30.0, 1.04),
    "MACH": ("CNC machining", 36.0, 55.0, 1.03),
    "PAINT": ("Powder coat", 27.0, 40.0, 0.93),
    "ASSY": ("Assembly", 29.0, 18.0, 1.01),
    "INSP": ("Final inspection", 33.0, 15.0, 0.98),
}

# id, description, class, unit of measure, standard cost, is steel
RAW_MATERIALS = [
    ("RM-CRS-11GA", "Sheet, CRS 11ga 48x96", "RAW-STL", "EA", 118.00, True),
    ("RM-CRS-14GA", "Sheet, CRS 14ga 48x96", "RAW-STL", "EA", 84.00, True),
    ("RM-HRS-PL38", "Plate, HRS 3/8 x 48x96", "RAW-STL", "EA", 410.00, True),
    ("RM-TUBE-2SQ", "Tube, 2in sq x 11ga, 24ft", "RAW-STL", "EA", 96.00, True),
    ("RM-TUBE-1RD", "Tube, 1in rd x 14ga, 24ft", "RAW-STL", "EA", 41.00, True),
    ("RM-ANG-2X2", "Angle, 2x2x3/16, 20ft", "RAW-STL", "EA", 58.00, True),
    ("RM-BAR-1RD", "Bar, 1in rd 1045, 12ft", "RAW-STL", "EA", 63.00, True),
    ("RM-FLAT-1X4", "Flat bar, 1/4x4, 20ft", "RAW-STL", "EA", 72.00, True),
    ("RM-SS-16GA", "Sheet, 304 SS 16ga 48x96", "RAW-SS", "EA", 265.00, False),
    ("RM-AL-090", "Sheet, 5052 AL .090 48x144", "RAW-AL", "EA", 212.00, False),
    ("HW-BOLT-KIT", "Hardware kit, zinc bolts", "HDWR", "EA", 3.40, False),
    ("HW-HINGE-SS", "Hinge, SS continuous 36in", "HDWR", "EA", 18.50, False),
    ("HW-CASTER-5", "Caster, 5in swivel w/ brake", "HDWR", "EA", 14.75, False),
    ("PT-PWD-BLK", "Powder, black texture", "PAINT", "LB", 7.90, False),
    ("PT-PWD-GRY", "Powder, ASA 61 gray", "PAINT", "LB", 8.60, False),
]

FAMILIES = {
    # prefix: (class, description stem, routing, materials, price band)
    "BRK": ("BRKT", "Mounting bracket", ["LASER", "BRAKE", "PAINT", "INSP"],
            [("RM-CRS-11GA", 0.04, 0.09), ("PT-PWD-BLK", 0.2, 0.4)]),
    "GRD": ("GUARD", "Machine guard panel", ["LASER", "BRAKE", "PAINT", "INSP"],
            [("RM-CRS-14GA", 0.10, 0.25), ("PT-PWD-GRY", 0.5, 1.0), ("HW-BOLT-KIT", 1, 1)]),
    "FRM": ("FRAME", "Weldment frame", ["SAW", "WELD", "PAINT", "INSP"],
            [("RM-TUBE-2SQ", 0.4, 1.2), ("RM-ANG-2X2", 0.2, 0.5), ("PT-PWD-BLK", 1.0, 2.5)]),
    "ENC": ("ENCL", "Electrical enclosure", ["LASER", "BRAKE", "WELD", "PAINT", "ASSY", "INSP"],
            [("RM-CRS-14GA", 0.3, 0.6), ("HW-HINGE-SS", 1, 2), ("PT-PWD-GRY", 1.0, 2.0)]),
    "SHF": ("SHAFT", "Machined shaft", ["SAW", "MACH", "INSP"],
            [("RM-BAR-1RD", 0.15, 0.4)]),
    "CRT": ("CART", "Shop cart", ["SAW", "WELD", "PAINT", "ASSY", "INSP"],
            [("RM-TUBE-1RD", 0.8, 1.5), ("RM-CRS-11GA", 0.2, 0.4), ("HW-CASTER-5", 4, 4),
             ("PT-PWD-BLK", 2.0, 3.0)]),
    "BSE": ("BASE", "Base plate", ["LASER", "MACH", "PAINT", "INSP"],
            [("RM-HRS-PL38", 0.08, 0.2), ("PT-PWD-GRY", 0.4, 0.8)]),
}
FAMILY_COUNTS = {"BRK": 7, "GRD": 5, "FRM": 6, "ENC": 5, "SHF": 4, "CRT": 3, "BSE": 4}

# Per-piece run standard (hours) by operation, low/high, and setup hours.
RUN_STD = {
    "SAW": (0.03, 0.12), "LASER": (0.02, 0.10), "BRAKE": (0.03, 0.12),
    "WELD": (0.25, 0.90), "MACH": (0.15, 0.50), "PAINT": (0.03, 0.10),
    "ASSY": (0.10, 0.40), "INSP": (0.02, 0.06),
}
SETUP = {"SAW": 0.25, "LASER": 0.4, "BRAKE": 0.6, "WELD": 0.75, "MACH": 1.25,
         "PAINT": 0.5, "ASSY": 0.25, "INSP": 0.15}

WORD_A = ["North", "Lake", "Iron", "Cedar", "Copper", "Granite", "Harbor", "Prairie",
          "Summit", "Valley", "Kettle", "Ridge", "Elm", "Bay", "Stone", "Hollow"]
WORD_B = ["Equipment", "Conveyor", "Packaging", "Agri Systems", "Controls", "Machine Works",
          "Material Handling", "Power", "Automation", "Products", "Industries", "Fluid Systems"]
FIRST = ["Alex", "Jordan", "Casey", "Morgan", "Riley", "Taylor", "Jamie", "Drew", "Quinn",
         "Avery", "Rowan", "Dana", "Reese", "Kendall", "Parker", "Sam", "Hayden", "Emery",
         "Blake", "Shawn"]
LAST = ["Okafor", "Lindqvist", "Marsh", "Delgado", "Brennan", "Kowalski", "Haddad", "Pruitt",
        "Navarro", "Albright", "Szabo", "Whitlock", "Ferreira", "Castellano", "Moreau", "Tran",
        "Galloway", "Nakamura", "Ostrowski", "Vance"]
INDIRECT_CODES = ["MAINT", "CLEAN", "MEET", "TRAIN", "WAIT-MTL"]


def ts(d: date | datetime) -> str:
    """Kinetic-style timestamp string (no time zone)."""
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%dT%H:%M:%S")
    return d.strftime("%Y-%m-%dT00:00:00")


def add_business_days(d: date, n: int) -> date:
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    while remaining:
        d += timedelta(days=step)
        if d.weekday() < 5:
            remaining -= 1
    return d


def business_days(a: date, b: date) -> list[date]:
    """Business days from a to b inclusive."""
    out, d = [], a
    while d <= b:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def next_business_day(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def steel_factor(d: date) -> float:
    return STEEL_INCREASE if d >= STEEL_INCREASE_ON else 1.0


@dataclass
class Op:
    opr_seq: int
    op_code: str
    setup_hrs: float
    run_std: float  # hours per piece


def generate(seed: int = SEED) -> dict[str, list[dict]]:
    rng = random.Random(seed)
    t: dict[str, list[dict]] = defaultdict(list)

    # ---- resource groups and employees -----------------------------------
    for rg, (desc, lr, br, _) in RESOURCE_GROUPS.items():
        t["ResourceGroup"].append({"Company": COMPANY, "ResourceGrpID": rg, "Description": desc,
                                   "LaborRate": lr, "BurdenRate": br})
    staffing = {"SAW": 2, "LASER": 2, "BRAKE": 2, "WELD": 4, "MACH": 2, "PAINT": 2,
                "ASSY": 2, "INSP": 2}
    employees: dict[str, list[dict]] = defaultdict(list)
    names = rng.sample([(f, l) for f in FIRST for l in LAST], 19)
    emp_id = 1001
    for rg, n in staffing.items():
        for _ in range(n):
            first, last = names.pop()
            hire = START - timedelta(days=rng.randint(200, 3000))
            e = {"Company": COMPANY, "EmpID": str(emp_id), "FirstName": first, "LastName": last,
                 "ResourceGrpID": rg, "HireDate": ts(hire), "EmpStatus": "A",
                 "_skill": rng.uniform(0.94, 1.06)}
            employees[rg].append(e)
            emp_id += 1
    # the welder who left in June, and the new welder hired in May
    leaving = employees["WELD"][1]
    leaving["_term"] = WELD_SHORT_FROM
    leaving["EmpStatus"] = "I"
    first, last = names.pop()
    new_welder = {"Company": COMPANY, "EmpID": str(emp_id), "FirstName": first, "LastName": last,
                  "ResourceGrpID": "WELD", "HireDate": ts(NEW_WELDER_HIRED), "EmpStatus": "A",
                  "_skill": 1.0, "_new": True}
    employees["WELD"].append(new_welder)
    for rg in employees:
        for e in employees[rg]:
            t["EmpBasic"].append({k: v for k, v in e.items() if not k.startswith("_")})

    def available(rg: str, d: date) -> list[dict]:
        out = []
        for e in employees[rg]:
            if e.get("_term") and d >= e["_term"]:
                continue
            if e.get("_new") and d < NEW_WELDER_HIRED:
                continue
            out.append(e)
        return out

    def emp_factor(e: dict, d: date) -> float:
        if e.get("_new"):
            months = (d - NEW_WELDER_HIRED).days / 30.4
            return max(1.04, 1.45 - 0.09 * months)  # slower at first, levels off
        return e["_skill"]

    # ---- parts -----------------------------------------------------------
    raw_cost = {}
    for pn, desc, cls, ium, cost, _steel in RAW_MATERIALS:
        raw_cost[pn] = cost
        t["Part"].append({"Company": COMPANY, "PartNum": pn, "PartDescription": desc,
                          "TypeCode": "P", "ClassID": cls, "IUM": ium, "UnitPrice": 0.0,
                          "StdMaterialCost": cost, "StdLaborCost": 0.0, "StdBurdenCost": 0.0,
                          "InActive": False})
    is_steel = {pn: s for pn, *_x, s in RAW_MATERIALS}

    routings: dict[str, list[Op]] = {}
    boms: dict[str, list[tuple[str, float]]] = {}
    part_price: dict[str, float] = {}
    part_std: dict[str, float] = {}
    mfg_parts: list[str] = []
    variants = ["11ga", "14ga", "3-hole", "4-hole", "LH", "RH", "heavy duty", "compact",
                "24in", "36in", "48in", "w/ gusset", "slotted", "type B"]
    for fam, (cls, stem, ops, mats) in FAMILIES.items():
        for i in range(FAMILY_COUNTS[fam]):
            pn = f"{fam}-{rng.randint(1, 9)}{rng.randint(0, 9)}{i}{rng.randint(0, 9)}"
            seq_ops = []
            for k, oc in enumerate(ops):
                lo, hi = RUN_STD[oc]
                seq_ops.append(Op((k + 1) * 10, oc, round(SETUP[oc] * rng.uniform(0.7, 1.4), 2),
                                  round(rng.uniform(lo, hi), 3)))
            bom = []
            for mpn, lo, hi in mats:
                qty = lo if lo == hi else round(rng.uniform(lo, hi), 3)
                bom.append((mpn, qty))
            lab = sum(o.run_std * RESOURCE_GROUPS[o.op_code][1] for o in seq_ops)
            bur = sum(o.run_std * RESOURCE_GROUPS[o.op_code][2] for o in seq_ops)
            mtl = sum(q * raw_cost[m] for m, q in bom)
            std = mtl + lab + bur
            price = round(std * rng.uniform(1.35, 1.65) + 4, 2)
            routings[pn], boms[pn], part_price[pn], part_std[pn] = seq_ops, bom, price, std
            mfg_parts.append(pn)
            t["Part"].append({"Company": COMPANY, "PartNum": pn,
                              "PartDescription": f"{stem}, {rng.choice(variants)}",
                              "TypeCode": "M", "ClassID": cls, "IUM": "EA", "UnitPrice": price,
                              "StdMaterialCost": round(mtl, 4), "StdLaborCost": round(lab, 4),
                              "StdBurdenCost": round(bur, 4), "InActive": False})
    # aluminum is only used by one low-volume enclosure, and it was overbought
    al_part = [p for p in mfg_parts if p.startswith("ENC")][-1]
    boms[al_part] = [("RM-AL-090", 0.35), ("HW-HINGE-SS", 2), ("PT-PWD-GRY", 1.2)]
    # two finished parts that were built to stock and then dropped off the price list
    obsolete = []
    for fam, desc in (("ENC", "Electrical enclosure, legacy 20in"), ("GRD", "Guard panel, old style")):
        pn = f"{fam}-0{rng.randint(100, 999)}"
        obsolete.append(pn)
        std = 55.0 if fam == "ENC" else 31.0
        part_std[pn] = std
        t["Part"].append({"Company": COMPANY, "PartNum": pn, "PartDescription": desc,
                          "TypeCode": "M", "ClassID": "ENCL" if fam == "ENC" else "GUARD",
                          "IUM": "EA", "UnitPrice": round(std * 1.5, 2),
                          "StdMaterialCost": round(std * 0.5, 4), "StdLaborCost": round(std * 0.3, 4),
                          "StdBurdenCost": round(std * 0.2, 4), "InActive": True})
    for pn, *_x in RAW_MATERIALS:
        part_std[pn] = raw_cost[pn]
    # planted: three frames whose weld standard is too low
    bad_weld_parts = [p for p in mfg_parts if p.startswith("FRM")][:3]
    low_volume = {al_part}

    # ---- customers -------------------------------------------------------
    cust_names = set()
    while len(cust_names) < 22:
        stem = rng.choice(WORD_A)
        if rng.random() < 0.35:
            stem += rng.choice(["wood", "field", "brook", "port", "dale", "ton"])
        cust_names.add(f"{stem} {rng.choice(WORD_B)}")
    customers = []
    states = ["OH", "OH", "OH", "PA", "MI", "IN", "KY", "WV", "NY", "IL"]
    for i, name in enumerate(sorted(cust_names)):
        cid = "".join(w[0] for w in name.split())[:3].upper() + f"{i + 1:02d}"
        weight = rng.choice([1, 1, 1, 2, 2, 3, 5])
        c = {"Company": COMPANY, "CustNum": i + 1, "CustID": cid, "Name": name,
             "State": rng.choice(states), "TermsCode": rng.choice(["N30", "N30", "N45", "2/10N30"]),
             "_weight": weight, "_parts": rng.sample(mfg_parts, rng.randint(3, 7)),
             "_tight": False}
        customers.append(c)
    customers[4]["_tight"] = True  # asks for one to two weeks on everything
    customers[4]["_weight"] = 3
    for c in customers:
        if al_part in c["_parts"]:
            c["_parts"].remove(al_part)
    customers[7]["_parts"].append(al_part)
    for c in customers:
        t["Customer"].append({k: v for k, v in c.items() if not k.startswith("_")})
    cust_weights = [c["_weight"] for c in customers]

    # ---- sales orders, releases, jobs --------------------------------------
    order_num, job_num, pack_num = 50120, 24000, 70400
    tran_num = 1
    labor_hed = 1
    labor_seq = 1
    job_events = []  # (date, kind, payload) for inventory simulation

    def season(d: date) -> float:
        return 1.0 + 0.15 * math.sin((d.timetuple().tm_yday / 365.0) * 2 * math.pi - 1.2) + \
            0.10 * ((d - START).days / 425)

    d = START
    while d < AS_OF:
        if d.weekday() >= 5:
            d += timedelta(days=1)
            continue
        n_orders = sum(1 for _ in range(5) if rng.random() < 0.38 * season(d))
        for _ in range(n_orders):
            cust = rng.choices(customers, weights=cust_weights)[0]
            order_num += 1
            lines = rng.choices([1, 1, 2, 2, 3, 4], k=1)[0]
            order_amt = 0.0
            hed = {"Company": COMPANY, "OrderNum": order_num, "CustNum": cust["CustNum"],
                   "OrderDate": ts(d), "PONum": f"PO-{rng.randint(10000, 99999)}",
                   "OpenOrder": False, "OrderAmt": 0.0}
            for line in range(1, lines + 1):
                pn = rng.choice(cust["_parts"])
                if pn in low_volume and rng.random() < 0.85:
                    pn = rng.choice([p for p in cust["_parts"] if p != pn] or mfg_parts[:1])
                n_rel = 1 if rng.random() < 0.8 else 2
                rel_qtys = [rng.choice([5, 10, 10, 12, 20, 25, 25, 40, 50, 60, 100])
                            if not pn.startswith(("CRT", "ENC", "FRM")) else rng.choice([2, 4, 5, 6, 8, 10, 12])
                            for _ in range(n_rel)]
                price = part_price[pn]
                order_qty = sum(rel_qtys)
                order_amt += order_qty * price
                t["OrderDtl"].append({"Company": COMPANY, "OrderNum": order_num, "OrderLine": line,
                                      "PartNum": pn, "OrderQty": order_qty, "UnitPrice": price,
                                      "LineDesc": next(p["PartDescription"] for p in t["Part"]
                                                       if p["PartNum"] == pn)})
                for rel in range(1, n_rel + 1):
                    qty = rel_qtys[rel - 1]
                    lead = rng.randint(7, 10) if cust["_tight"] else rng.randint(15, 32)
                    lead += (rel - 1) * rng.randint(10, 25)
                    req = next_business_day(add_business_days(d, lead))
                    _build_release(
                        rng, t, d, cust, order_num, line, rel, pn, qty, req, routings[pn], boms[pn],
                        available, emp_factor, part_std, bad_weld_parts, job_events,
                        counters := {"job": job_num, "pack": pack_num, "hed": labor_hed,
                                     "seq": labor_seq},
                    )
                    job_num, pack_num = counters["job"], counters["pack"]
                    labor_hed, labor_seq = counters["hed"], counters["seq"]
            hed["OrderAmt"] = round(order_amt, 2)
            t["OrderHed"].append(hed)
        d += timedelta(days=1)

    # mark orders open if any release is still open
    open_orders = {r["OrderNum"] for r in t["OrderRel"] if r["OpenRelease"]}
    for h in t["OrderHed"]:
        h["OpenOrder"] = h["OrderNum"] in open_orders

    # ---- stalled jobs (planted) -------------------------------------------
    stalled_starts = [date(2026, 7, 21), date(2026, 8, 12), date(2026, 9, 2), date(2026, 9, 24)]
    stalled_parts = [p for p in mfg_parts if p.startswith(("ENC", "CRT", "FRM"))][-4:]
    for sd, pn in zip(stalled_starts, stalled_parts):
        job_num += 1
        jn = str(job_num)
        qty = rng.choice([4, 6, 8])
        t["JobHead"].append({"Company": COMPANY, "JobNum": jn, "PartNum": pn, "ProdQty": qty,
                             "QtyCompleted": 0, "StartDate": ts(sd),
                             "ReqDueDate": ts(add_business_days(sd, 20)),
                             "DueDate": ts(add_business_days(sd, 18)), "JobReleased": True,
                             "JobEngineered": True, "JobComplete": False, "JobCompletionDate": None,
                             "JobClosed": False, "ClosedDate": None,
                             "CommentText": "On hold"})
        counters = {"hed": labor_hed, "seq": labor_seq}
        cursor = sd
        for k, op in enumerate(routings[pn]):
            done = k == 0
            act_set = act_prod = 0.0
            qty_done = 0
            if done:
                e = rng.choice(available(op.op_code, cursor))
                rate, brate = RESOURCE_GROUPS[op.op_code][1], RESOURCE_GROUPS[op.op_code][2]
                act_set = round(op.setup_hrs * rng.uniform(0.9, 1.2), 2)
                act_prod = round(op.run_std * qty * rng.uniform(0.95, 1.1), 2)
                for lt, hrs, q in (("S", act_set, 0), ("P", act_prod, qty)):
                    _labor_row(t, counters, e, cursor, jn, op, lt, hrs, q, rate, brate)
                qty_done = qty
            t["JobOper"].append(_oper_row(jn, op, qty, qty_done, done, act_set, act_prod))
        labor_hed, labor_seq = counters["hed"], counters["seq"]
        for k, (mpn, qper) in enumerate(boms[pn]):
            req_q = round(qper * qty, 3)
            unit = raw_cost[mpn] * (steel_factor(sd) if is_steel[mpn] else 1.0)
            t["JobMtl"].append({"Company": COMPANY, "JobNum": jn, "AssemblySeq": 0,
                                "MtlSeq": (k + 1) * 10, "PartNum": mpn, "QtyPer": qper,
                                "RequiredQty": req_q, "IssuedQty": req_q,
                                "EstUnitCost": raw_cost[mpn], "IssuedComplete": True})
            job_events.append((sd, 1, "STK-MTL", mpn, req_q, round(unit, 4), jn, None, None))

    # ---- indirect labor --------------------------------------------------
    counters = {"hed": labor_hed, "seq": labor_seq}
    for day in business_days(START, AS_OF - timedelta(days=1)):
        for rg in employees:
            for e in available(rg, day):
                if rng.random() < 0.35:
                    hrs = round(rng.choice([0.25, 0.5, 0.5, 0.75, 1.0, 1.5]), 2)
                    code = rng.choice(INDIRECT_CODES)
                    if rg == "WELD" and WELD_SHORT_FROM <= day <= WELD_SHORT_TO:
                        hrs = round(hrs * 0.5, 2)
                    _labor_row(t, counters, e, day, None, None, "I", hrs, 0,
                               RESOURCE_GROUPS[rg][1], 0.0, indirect=code)

    # ---- inventory: PartTran and on-hand ----------------------------------
    _simulate_inventory(rng, t, job_events, raw_cost, is_steel, part_std, obsolete, tran_num)

    return dict(t)


def _oper_row(jn, op: Op, qty, qty_done, done, act_set, act_prod) -> dict:
    return {"Company": COMPANY, "JobNum": jn, "AssemblySeq": 0, "OprSeq": op.opr_seq,
            "OpCode": op.op_code, "ResourceGrpID": op.op_code,
            "EstSetHours": op.setup_hrs, "EstProdHours": round(op.run_std * qty, 4),
            "ProdStandard": op.run_std, "StdFormat": "HP", "RunQty": qty,
            "QtyCompleted": qty_done, "OpComplete": done,
            "ActSetupHours": round(act_set, 2), "ActProdHours": round(act_prod, 2)}


def _labor_row(t, counters, e, day, jn, op, labor_type, hrs, qty, rate, brate, indirect=None):
    t["LaborDtl"].append({
        "Company": COMPANY, "LaborHedSeq": counters["hed"], "LaborDtlSeq": counters["seq"],
        "EmployeeNum": e["EmpID"], "ClockInDate": ts(day), "LaborType": labor_type,
        "JobNum": jn or "", "AssemblySeq": 0, "OprSeq": op.opr_seq if op else 0,
        "OpCode": op.op_code if op else "", "ResourceGrpID": op.op_code if op else e["ResourceGrpID"],
        "IndirectCode": indirect or "", "LaborHrs": round(hrs, 2),
        "BurdenHrs": round(hrs, 2) if labor_type != "I" else 0.0, "LaborQty": qty,
        "LaborRate": rate, "BurdenRate": brate})
    counters["seq"] += 1
    if counters["seq"] % 7 == 0:
        counters["hed"] += 1


def _build_release(rng, t, order_date, cust, order_num, line, rel, pn, qty, req, ops, bom,
                   available, emp_factor, part_std, bad_weld_parts, job_events, counters):
    t["OrderRel"].append({"Company": COMPANY, "OrderNum": order_num, "OrderLine": line,
                          "OrderRelNum": rel, "PartNum": pn, "OurReqQty": qty,
                          "ReqDate": ts(req), "NeedByDate": ts(add_business_days(req, 2)),
                          "OpenRelease": True, "FirmRelease": True})
    rel_row = t["OrderRel"][-1]
    counters["job"] += 1
    jn = str(counters["job"])
    start = next_business_day(add_business_days(order_date, rng.randint(1, 3)))
    if rel > 1:
        start = max(start, add_business_days(req, -rng.randint(10, 16)))
    overrun = rng.choice([1, 2, 3]) if rng.random() < 0.1 else 0
    prod_qty = qty + overrun

    # walk the routing to get a completion date
    cursor = start
    op_windows = []
    for op in ops:
        work_hrs = op.setup_hrs + op.run_std * prod_qty
        queue = rng.choice([0, 1, 1, 2, 2, 3, 4])
        if op.op_code == "WELD":
            queue += rng.choice([0, 1, 2, 3])
            if WELD_SHORT_FROM <= cursor <= WELD_SHORT_TO:
                queue += rng.randint(4, 12)
        if cust["_tight"]:
            queue = max(0, queue - 1)
        dur = max(1, math.ceil(work_hrs / 6.5))
        op_start = add_business_days(cursor, queue) if queue else cursor
        op_end = add_business_days(op_start, dur - 1)
        op_windows.append((op, op_start, op_end))
        cursor = op_end
    completion = cursor
    released = start < AS_OF
    complete = completion < AS_OF

    job = {"Company": COMPANY, "JobNum": jn, "PartNum": pn, "ProdQty": prod_qty,
           "QtyCompleted": prod_qty if complete else 0, "StartDate": ts(start),
           "ReqDueDate": ts(req), "DueDate": ts(add_business_days(req, -1)),
           "JobReleased": released, "JobEngineered": True, "JobComplete": complete,
           "JobCompletionDate": ts(completion) if complete else None,
           "JobClosed": False, "ClosedDate": None, "CommentText": ""}
    if complete:
        close = date(completion.year + (completion.month == 12), completion.month % 12 + 1, 5)
        if close < AS_OF:
            job["JobClosed"], job["ClosedDate"] = True, ts(close)
    t["JobHead"].append(job)
    t["JobProd"].append({"Company": COMPANY, "JobNum": jn, "OrderNum": order_num,
                         "OrderLine": line, "OrderRelNum": rel, "ProdQty": qty,
                         "WarehouseCode": "MAIN"})

    # operations and labor
    for op, op_start, op_end in op_windows:
        days = [dd for dd in business_days(op_start, op_end) if dd < AS_OF]
        op_done = op_end < AS_OF
        rg_rate, rg_burden, rg_factor = RESOURCE_GROUPS[op.op_code][1:]
        act_set = act_prod = 0.0
        qty_done = 0
        if days:
            pool = available(op.op_code, days[0])
            e = rng.choice(pool)
            f = rg_factor * emp_factor(e, days[0]) * math.exp(rng.gauss(0, 0.12))
            if op.op_code == "WELD" and pn in bad_weld_parts:
                f *= 1.38
            total_prod = op.run_std * prod_qty * f
            all_days = business_days(op_start, op_end)
            set_hrs = round(op.setup_hrs * math.exp(rng.gauss(0, 0.2)), 2)
            _labor_row(t, counters, e, days[0], jn, op, "S", set_hrs, 0, rg_rate, rg_burden)
            act_set = set_hrs
            per_day = total_prod / len(all_days)
            q_left = prod_qty
            for i, dd in enumerate(days):
                last = op_done and i == len(days) - 1
                q = q_left if last else min(q_left, round(prod_qty / len(all_days)))
                hrs = round(per_day, 2)
                if hrs <= 0 and q == 0:
                    continue
                _labor_row(t, counters, e, dd, jn, op, "P", max(hrs, 0.05), q, rg_rate, rg_burden)
                act_prod += max(hrs, 0.05)
                q_left -= q
                qty_done += q
        t["JobOper"].append(_oper_row(jn, op, prod_qty, qty_done, op_done, act_set, act_prod))

    # material issued at job start (laser parts scrap a little more)
    if released:
        for k, (mpn, qper) in enumerate(bom):
            req_q = round(qper * prod_qty, 3)
            scrap = rng.uniform(1.0, 1.03)
            if any(o.op_code == "LASER" for o in ops) and pn.startswith("GRD"):
                scrap += 0.04
            issued = round(req_q * scrap, 3)
            t["JobMtl"].append({"Company": COMPANY, "JobNum": jn, "AssemblySeq": 0,
                                "MtlSeq": (k + 1) * 10, "PartNum": mpn, "QtyPer": qper,
                                "RequiredQty": req_q, "IssuedQty": issued,
                                "EstUnitCost": part_std[mpn], "IssuedComplete": True})
            job_events.append((start, 1, "STK-MTL", mpn, issued, None, jn, None, None))
    else:
        for k, (mpn, qper) in enumerate(bom):
            t["JobMtl"].append({"Company": COMPANY, "JobNum": jn, "AssemblySeq": 0,
                                "MtlSeq": (k + 1) * 10, "PartNum": mpn, "QtyPer": qper,
                                "RequiredQty": round(qper * prod_qty, 3), "IssuedQty": 0.0,
                                "EstUnitCost": part_std[mpn], "IssuedComplete": False})

    # receipt to stock and shipment(s)
    if complete:
        job_events.append((completion, 2, "MFG-STK", pn, prod_qty, None, jn, None, None))
        ship = next_business_day(add_business_days(completion, rng.choice([0, 0, 1, 1, 2])))
        split = rng.random() < 0.08 and qty >= 4
        shipments = []
        if split:
            first = max(1, qty // 2)
            later = next_business_day(add_business_days(ship, rng.randint(3, 8)))
            shipments = [(ship, first), (later, qty - first)]
        else:
            shipments = [(ship, qty)]
        shipped = 0
        for sd, sq in shipments:
            if sd >= AS_OF:
                continue
            counters["pack"] += 1
            t["ShipHead"].append({"Company": COMPANY, "PackNum": counters["pack"],
                                  "CustNum": cust["CustNum"], "ShipDate": ts(sd),
                                  "ShipViaCode": rng.choice(["UPS", "LTL", "BWF-TRK", "CPU"]),
                                  "ReadyToInvoice": True})
            t["ShipDtl"].append({"Company": COMPANY, "PackNum": counters["pack"], "PackLine": 1,
                                 "OrderNum": order_num, "OrderLine": line, "OrderRelNum": rel,
                                 "PartNum": pn, "OurInventoryShipQty": sq, "JobNum": jn})
            job_events.append((sd, 3, "STK-CUS", pn, sq, None, None, order_num, counters["pack"]))
            shipped += sq
        if shipped >= qty:
            rel_row["OpenRelease"] = False


def _simulate_inventory(rng, t, job_events, raw_cost, is_steel, part_std, obsolete, tran_num):
    """Turn dated job events into PartTran rows and end on-hand balances."""
    events = list(job_events)
    # monthly usage estimate per raw material, for reorder points
    usage = defaultdict(float)
    for e in events:
        if e[2] == "STK-MTL":
            usage[e[3]] += e[4]
    span_days = (AS_OF - START).days
    daily = {pn: usage[pn] / span_days for pn in raw_cost}

    balance: dict[str, float] = defaultdict(float)
    opening: dict[str, float] = {}
    for pn in raw_cost:
        opening[pn] = round(daily[pn] * 35, 0) + 5
    opening["RM-AL-090"] = 46.0         # overbought aluminum
    opening["HW-HINGE-SS"] = 1400.0     # a pallet of hinges bought on a price break
    for pn in obsolete:
        opening[pn] = 38.0 if pn.startswith("ENC") else 120.0
    for pn, q in opening.items():
        balance[pn] = q

    # cycle-count adjustments, a few a month
    d = START
    while d < AS_OF:
        for _ in range(rng.randint(1, 3)):
            pn = rng.choice(list(raw_cost))
            q = rng.choice([-3, -2, -1, 1, 2]) if raw_cost[pn] > 20 else rng.choice([-25, -10, 10, 15])
            events.append((d + timedelta(days=rng.randint(20, 27)), 4, "ADJ-QTY", pn, q, None,
                           None, None, None))
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    events = [e for e in events if e[0] < AS_OF]
    events.sort(key=lambda e: (e[0], e[1]))

    pending: list[tuple[date, str, float]] = []  # open purchase receipts
    on_order: dict[str, bool] = defaultdict(bool)
    rows = t["PartTran"]

    def unit_cost(pn: str, d: date) -> float:
        if pn in raw_cost:
            return round(raw_cost[pn] * (steel_factor(d) if is_steel[pn] else 1.0), 4)
        return round(part_std[pn], 4)

    def post(d, tran_type, pn, qty, jn=None, order=None, pack=None, cost=None, ref=""):
        nonlocal tran_num
        signed = qty if tran_type in ("PUR-STK", "MFG-STK") else -qty
        if tran_type == "ADJ-QTY":
            signed = qty
        balance[pn] = round(balance[pn] + signed, 4)
        rows.append({"Company": COMPANY, "TranNum": tran_num, "TranDate": ts(d),
                     "SysTime": rng.randint(21600, 61200), "PartNum": pn,
                     "WareHouseCode": "MAIN", "BinNum": "A-01" if pn in raw_cost else "FG-01",
                     "TranType": tran_type, "TranQty": qty, "UM": "EA",
                     "MtlUnitCost": cost if cost is not None else unit_cost(pn, d),
                     "JobNum": jn or "", "OrderNum": order or 0, "PackNum": pack or 0,
                     "TranReference": ref})
        tran_num += 1

    for e in events:
        d, _, tran_type, pn, qty, cost, jn, order, pack = e
        # receive anything due on or before today
        for p in [p for p in pending if p[0] <= d]:
            post(p[0], "PUR-STK", p[1], p[2], ref="PO receipt")
            on_order[p[1]] = False
            pending.remove(p)
        if tran_type == "STK-MTL":
            if balance[pn] < qty:
                buy = math.ceil(qty - balance[pn] + daily[pn] * 10)
                post(d, "PUR-STK", pn, buy, ref="Expedite")
            post(d, "STK-MTL", pn, qty, jn=jn, cost=cost)
            rop = daily[pn] * 14
            if balance[pn] < rop and not on_order[pn] and pn not in ("RM-AL-090", "HW-HINGE-SS"):
                lot = max(1, math.ceil(daily[pn] * 40))
                pending.append((next_business_day(d + timedelta(days=rng.randint(5, 9))), pn, lot))
                on_order[pn] = True
        elif tran_type == "MFG-STK":
            post(d, "MFG-STK", pn, qty, jn=jn)
        elif tran_type == "STK-CUS":
            post(d, "STK-CUS", pn, qty, order=order, pack=pack)
        elif tran_type == "ADJ-QTY":
            if balance[pn] + qty < 0:
                continue
            post(d, "ADJ-QTY", pn, qty, ref="Cycle count")
    for p in pending:
        if p[0] < AS_OF:
            post(p[0], "PUR-STK", p[1], p[2], ref="PO receipt")
    rows.sort(key=lambda r: (r["TranDate"], r["TranNum"]))

    for pn, q in sorted(balance.items()):
        if abs(q) < 1e-9 and pn not in raw_cost:
            continue
        t["PartWhse"].append({"Company": COMPANY, "PartNum": pn, "WarehouseCode": "MAIN",
                              "OnHandQty": round(q, 3), "AllocatedQty": 0.0})


if __name__ == "__main__":
    data = generate()
    for name, rows in sorted(data.items()):
        print(f"{name:14s} {len(rows):>7,d}")
