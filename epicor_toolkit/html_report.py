"""Render the report tables as one self-contained HTML page.

No JavaScript libraries and no network: charts are inline SVG, so the file can
be emailed or dropped on a share and opened anywhere. Every chart has a table
view underneath it.
"""

from __future__ import annotations

import html
from datetime import date
from pathlib import Path
from typing import Any, Callable

import duckdb

OTD_TARGET = 0.95


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def pct(v: float | None, digits: int = 0) -> str:
    return "" if v is None else f"{v * 100:.{digits}f}%"


def signed_pct(v: float | None) -> str:
    return "" if v is None else f"{v * 100:+.0f}%"


def money(v: float | None) -> str:
    return "" if v is None else f"${v:,.0f}"


def num(v: float | None, digits: int = 0) -> str:
    return "" if v is None else f"{v:,.{digits}f}"


def _rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def table(rows: list[dict], columns: list[tuple[str, str, Callable[[Any], str] | None]],
          numeric: set[str] | None = None, caption: str = "") -> str:
    numeric = numeric or set()
    head = "".join(f'<th class="{"n" if k in numeric else ""}">{_esc(label)}</th>'
                   for k, label, _ in columns)
    body = []
    for r in rows:
        cells = "".join(
            f'<td class="{"n" if k in numeric else ""}">{_esc(fmt(r[k]) if fmt else r[k])}</td>'
            for k, _, fmt in columns)
        body.append(f"<tr>{cells}</tr>")
    cap = f"<caption>{_esc(caption)}</caption>" if caption else ""
    return f'<table>{cap}<thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def column_chart(labels: list[str], values: list[float], tips: list[str], *, vmax: float,
                 target: float | None = None, target_label: str = "", fmt=pct,
                 width: int = 720, height: int = 240) -> str:
    """Vertical bars, one series, optional dashed target line. Values 0..vmax."""
    left, right, top, bottom = 44, 12, 14, 34
    pw, ph = width - left - right, height - top - bottom
    n = len(values)
    slot = pw / max(n, 1)
    bw = min(36.0, slot * 0.62)
    y = lambda v: top + ph - (v / vmax) * ph  # noqa: E731
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" class="chart">']
    for frac in (0, 0.25, 0.5, 0.75, 1.0):
        gy = y(vmax * frac)
        parts.append(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{gy:.1f}" y2="{gy:.1f}"/>')
        parts.append(f'<text class="axis" x="{left - 6}" y="{gy + 4:.1f}" text-anchor="end">{_esc(fmt(vmax * frac))}</text>')
    for i, (lab, v, tip) in enumerate(zip(labels, values, tips)):
        x = left + i * slot + (slot - bw) / 2
        h = max(0.0, y(0) - y(v))
        r = min(4.0, bw / 2, h)
        x0, x1, y0, y1 = x, x + bw, y(v), y(0)
        path = (f"M{x0:.1f},{y1:.1f} V{y0 + r:.1f} Q{x0:.1f},{y0:.1f} {x0 + r:.1f},{y0:.1f} "
                f"H{x1 - r:.1f} Q{x1:.1f},{y0:.1f} {x1:.1f},{y0 + r:.1f} V{y1:.1f} Z")
        parts.append(f'<g class="hit" data-tip="{_esc(tip)}"><rect x="{left + i * slot:.1f}" y="{top}" '
                     f'width="{slot:.1f}" height="{ph}" fill="transparent"/>'
                     f'<path class="bar" d="{path}"/></g>')
        parts.append(f'<text class="axis" x="{x + bw / 2:.1f}" y="{height - bottom + 16}" '
                     f'text-anchor="middle">{_esc(lab)}</text>')
    if target is not None:
        ty = y(target)
        parts.append(f'<line class="target" x1="{left}" x2="{width - right}" y1="{ty:.1f}" y2="{ty:.1f}"/>')
        parts.append(f'<text class="axis strong" x="{width - right}" y="{ty - 5:.1f}" text-anchor="end">'
                     f'{_esc(target_label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def bar_chart(labels: list[str], values: list[float], tips: list[str], *, vmax: float,
              reference: float | None = None, reference_label: str = "", fmt=pct,
              width: int = 720) -> str:
    """Horizontal bars, one series, optional reference line (e.g. 100% of standard)."""
    row, left, right, top = 28, 150, 60, 22
    height = top + row * len(values) + 8
    pw = width - left - right
    x = lambda v: left + (v / vmax) * pw  # noqa: E731
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" class="chart">']
    for i, (lab, v, tip) in enumerate(zip(labels, values, tips)):
        y0 = top + i * row + 6
        bh = row - 12
        w = max(0.0, x(v) - left)
        r = min(4.0, bh / 2, w)
        path = (f"M{left},{y0} H{left + w - r:.1f} Q{left + w:.1f},{y0} {left + w:.1f},{y0 + r:.1f} "
                f"V{y0 + bh - r:.1f} Q{left + w:.1f},{y0 + bh} {left + w - r:.1f},{y0 + bh} H{left} Z")
        parts.append(f'<g class="hit" data-tip="{_esc(tip)}"><rect x="0" y="{top + i * row}" '
                     f'width="{width}" height="{row}" fill="transparent"/><path class="bar" d="{path}"/></g>')
        parts.append(f'<text class="label" x="{left - 8}" y="{y0 + bh / 2 + 4:.1f}" text-anchor="end">{_esc(lab)}</text>')
        parts.append(f'<text class="axis" x="{left + w + 6:.1f}" y="{y0 + bh / 2 + 4:.1f}">{_esc(fmt(v))}</text>')
    if reference is not None:
        rx = x(reference)
        parts.append(f'<line class="target" x1="{rx:.1f}" x2="{rx:.1f}" y1="{top - 4}" y2="{height - 4}"/>')
        parts.append(f'<text class="axis strong" x="{rx:.1f}" y="{top - 8}" text-anchor="middle">'
                     f'{_esc(reference_label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


CSS = """
.viz-root{color-scheme:light;--surface-1:#ffffff;--surface-2:#f6f6f4;--border:#e2e2de;
--text-primary:#191919;--text-secondary:#666666;--series-1:#257de0;--target:#191919;
--critical:#dc3c3d;--good:#0aac23;--warning:#fbb315}
@media (prefers-color-scheme: dark){:root:where(:not([data-theme="light"])) .viz-root{
color-scheme:dark;--surface-1:#191919;--surface-2:#222222;--border:#383838;--text-primary:#efefef;
--text-secondary:#9c9c9c;--series-1:#338ced;--target:#efefef}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#222222;
--border:#383838;--text-primary:#efefef;--text-secondary:#9c9c9c;--series-1:#338ced;--target:#efefef}
body{margin:0}
.viz-root{background:var(--surface-1);color:var(--text-primary);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:28px 20px 60px}
.wrap{max-width:980px;margin:0 auto}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 4px}
.sub,.note{color:var(--text-secondary)}.note{font-size:13px;margin:4px 0 12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0 8px}
.tile{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.tile .label{color:var(--text-secondary);font-size:12.5px}
.tile .value{font-size:28px;font-weight:600;font-variant-numeric:tabular-nums;margin-top:2px}
.tile .ctx{color:var(--text-secondary);font-size:12.5px}
.chart{width:100%;height:auto;display:block}
.chart .grid{stroke:var(--border);stroke-width:1}
.chart .axis{fill:var(--text-secondary);font-size:11.5px}
.chart .label{fill:var(--text-primary);font-size:12.5px}
.chart .strong{fill:var(--text-primary)}
.chart .bar{fill:var(--series-1)}
.chart .target{stroke:var(--target);stroke-width:1.5;stroke-dasharray:4 4}
.chart .hit:hover .bar{opacity:.8}
table{border-collapse:collapse;width:100%;margin:8px 0;font-variant-numeric:tabular-nums}
th,td{padding:6px 8px;border-bottom:1px solid var(--border);text-align:left;vertical-align:top}
th{color:var(--text-secondary);font-weight:500;font-size:12.5px}
td.n,th.n{text-align:right}
caption{text-align:left;color:var(--text-secondary);font-size:12.5px;padding-bottom:4px}
details{margin:6px 0 0}summary{cursor:pointer;color:var(--text-secondary);font-size:13px}
.flag{font-weight:600}
.status{display:inline-flex;gap:6px;align-items:center}
.dot{width:8px;height:8px;border-radius:50%;display:inline-block}
.dot.critical{background:var(--critical)}.dot.good{background:var(--good)}.dot.warning{background:var(--warning)}
#tip{position:fixed;pointer-events:none;background:var(--surface-2);color:var(--text-primary);
border:1px solid var(--border);border-radius:6px;padding:6px 8px;font-size:12.5px;display:none;
box-shadow:0 2px 8px rgba(0,0,0,.15);max-width:260px}
footer{margin-top:40px;color:var(--text-secondary);font-size:12.5px}
"""

JS = """
const tip=document.getElementById('tip');
document.querySelectorAll('.hit').forEach(g=>{
 g.addEventListener('mousemove',e=>{tip.textContent=g.dataset.tip;tip.style.display='block';
  tip.style.left=Math.min(e.clientX+12,innerWidth-270)+'px';tip.style.top=(e.clientY+12)+'px';});
 g.addEventListener('mouseleave',()=>{tip.style.display='none';});
});
"""


def build_html(db_path: str | Path, out_path: str | Path, as_of: date,
               company_name: str = "Bramblewood Fabrication") -> Path:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        q = lambda sql: _rows(con, sql)  # noqa: E731
        otd = q("SELECT * FROM rpt_otd_monthly ORDER BY due_month")
        last3 = q(f"""SELECT count(*) FILTER (WHERE on_time) / count(*) AS p, count(*) AS n
                     FROM rpt_otd_release WHERE req_date >= DATE '{as_of}' - INTERVAL 3 MONTH""")[0]
        t12 = q(f"""SELECT count(*) FILTER (WHERE on_time) / count(*) AS p
                   FROM rpt_otd_release WHERE req_date >= DATE '{as_of}' - INTERVAL 12 MONTH""")[0]
        customers = q("SELECT * FROM rpt_otd_customer ORDER BY otd_pct LIMIT 6")
        wip = q("SELECT * FROM rpt_wip_aging_summary")
        wip_tot = q("""SELECT count(*) AS jobs, coalesce(sum(wip_value),0) AS value,
                       count(*) FILTER (WHERE stalled) AS stalled,
                       coalesce(sum(wip_value) FILTER (WHERE stalled),0) AS stalled_value
                       FROM rpt_wip_aging""")[0]
        stalled = q("SELECT * FROM rpt_wip_aging WHERE stalled ORDER BY days_open DESC")
        variance = q("""SELECT * FROM rpt_cost_variance_part WHERE action LIKE 'Review %'
                        ORDER BY total_var DESC LIMIT 8""")
        price_parts = q("""SELECT count(*) FILTER (WHERE action = 'Update material standard cost')
                                  AS parts,
                           sum(mtl_price_var) AS price_var, sum(total_var) AS total_var
                           FROM rpt_cost_variance_part""")[0]
        cost_tot = q(f"""SELECT sum(total_var) / sum(est_total) AS p, count(*) AS jobs
                        FROM rpt_job_cost_variance
                        WHERE completion_date >= DATE '{as_of}' - INTERVAL 6 MONTH""")[0]
        eff = q(f"""SELECT resource_grp_id, sum(earned_hrs) / sum(production_hrs) AS eff,
                       sum(production_hrs) AS hrs
                   FROM rpt_labor_efficiency_monthly
                   WHERE month >= date_trunc('month', DATE '{as_of}' - INTERVAL 3 MONTH)
                   GROUP BY 1 ORDER BY eff""")
        eff_all = q(f"""SELECT sum(earned_hrs) / sum(production_hrs) AS eff
                       FROM rpt_labor_efficiency_monthly
                       WHERE month >= date_trunc('month', DATE '{as_of}' - INTERVAL 3 MONTH)""")[0]
        inv_class = q("SELECT * FROM rpt_inventory_turns_class")
        inv_tot = q("""SELECT turns, on_hand_value AS value, coalesce(flagged_value, 0) AS flagged
                       FROM rpt_inventory_turns_plant""")[0]
        slow = q("SELECT * FROM rpt_inventory_turns WHERE flag <> '' ORDER BY on_hand_value DESC")
        runs = q("""SELECT count(DISTINCT run_id) AS runs, sum(requests) AS requests,
                    sum(retries) AS retries FROM etl_runs""")[0]
    finally:
        con.close()

    def tile(label: str, value: str, ctx: str) -> str:
        return (f'<div class="tile"><div class="label">{_esc(label)}</div>'
                f'<div class="value">{_esc(value)}</div><div class="ctx">{_esc(ctx)}</div></div>')

    tiles = "".join([
        tile("On-time delivery, last 3 months", pct(last3["p"]),
             f"{pct(t12['p'])} over 12 months, target {pct(OTD_TARGET)}"),
        tile("Open jobs in WIP", str(wip_tot["jobs"]), f"{money(wip_tot['value'])} at cost so far"),
        tile("Stalled jobs", str(wip_tot["stalled"]),
             f"{money(wip_tot['stalled_value'])} with no labor in 3+ weeks"),
        tile("Job cost vs estimate, 6 months", signed_pct(cost_tot["p"]),
             f"across {cost_tot['jobs']} completed jobs"),
        tile("Production efficiency, 3 months", pct(eff_all["eff"]), "earned vs actual hours"),
        tile("Inventory turns, 12 months", num(inv_tot["turns"], 1),
             f"{money(inv_tot['flagged'])} of {money(inv_tot['value'])} is slow-moving"),
    ])

    months = [r["due_month"].strftime("%b %y") for r in otd]
    otd_chart = column_chart(
        months, [r["otd_pct"] for r in otd],
        [f"{r['due_month']:%B %Y}: {pct(r['otd_pct'])} on time ({r['releases_on_time']} of "
         f"{r['releases_due']} releases)" for r in otd],
        vmax=1.0, target=OTD_TARGET, target_label=f"Target {pct(OTD_TARGET)}")
    worst = min(otd, key=lambda r: r["otd_pct"]) if otd else None
    otd_table = table(otd, [("due_month", "Month", lambda d: d.strftime("%b %Y")),
                            ("releases_due", "Releases due", None),
                            ("releases_on_time", "On time", None),
                            ("otd_pct", "OTD", pct), ("otd_value_pct", "OTD by value", pct),
                            ("avg_days_late_when_late", "Avg days late", lambda v: num(v, 1))],
                      {"releases_due", "releases_on_time", "otd_pct", "otd_value_pct",
                       "avg_days_late_when_late"})
    cust_table = table(customers, [("customer_name", "Customer", None),
                                   ("releases_due", "Releases due", None),
                                   ("otd_pct", "OTD", pct),
                                   ("avg_days_late_when_late", "Avg days late", lambda v: num(v, 1)),
                                   ("median_lead_days", "Median lead time (days)", num),
                                   ("past_due_now", "Past due now", None)],
                       {"releases_due", "otd_pct", "avg_days_late_when_late", "median_lead_days",
                        "past_due_now"}, caption="Lowest on-time delivery, last 12 months")

    var_table = table(variance, [("part_num", "Part", None), ("description", "Description", None),
                                 ("jobs", "Jobs", None), ("hours_var_pct", "Hours vs std", signed_pct),
                                 ("worst_op_var_pct", "Worst op", signed_pct),
                                 ("total_var", "Cost over estimate", money),
                                 ("action", "Suggested action", None)],
                      {"jobs", "hours_var_pct", "worst_op_var_pct", "total_var"},
                      caption="Parts with a routing or scrap problem, jobs completed in the last 6 months")

    wip_order = ["0-15 days", "16-30 days", "31-60 days", "Over 60 days"]
    wip_by = {r["age_bucket"]: r for r in wip}
    wip_vals = [float(wip_by.get(b, {}).get("wip_value") or 0) for b in wip_order]
    wip_chart = bar_chart(
        wip_order, wip_vals,
        [f"{b}: {wip_by.get(b, {}).get('jobs', 0)} jobs, {money(v)}" for b, v in zip(wip_order, wip_vals)],
        vmax=max(wip_vals + [1]) * 1.15, fmt=money)
    stalled_table = table(stalled, [("job_num", "Job", None), ("part_num", "Part", None),
                                    ("start_date", "Started", None), ("days_open", "Days open", None),
                                    ("current_op", "Waiting at", None),
                                    ("days_since_labor", "Days since labor", None),
                                    ("wip_value", "WIP value", money), ("comment", "Note", None)],
                          {"days_open", "days_since_labor", "wip_value"},
                          caption="Stalled jobs: no labor in more than 21 days")

    eff_chart = bar_chart([r["resource_grp_id"] for r in eff], [r["eff"] for r in eff],
                          [f"{r['resource_grp_id']}: {pct(r['eff'])} of standard over "
                           f"{num(r['hrs'])} production hours" for r in eff],
                          vmax=1.3, reference=1.0, reference_label="Standard")
    eff_table = table(eff, [("resource_grp_id", "Resource group", None), ("eff", "Efficiency", pct),
                            ("hrs", "Production hours", num)], {"eff", "hrs"})

    inv_table = table(inv_class, [("class_id", "Class", None), ("on_hand_value", "On hand", money),
                                  ("usage_value_12m", "Used, 12 months", money),
                                  ("turns", "Turns", lambda v: num(v, 1)),
                                  ("flagged_value", "Slow-moving", money)],
                      {"on_hand_value", "usage_value_12m", "turns", "flagged_value"},
                      caption="Inventory by part class, at standard cost")
    slow_table = table(slow, [("part_num", "Part", None), ("description", "Description", None),
                              ("on_hand_qty", "On hand", num), ("on_hand_value", "Value", money),
                              ("last_movement", "Last movement", None), ("flag", "Flag", None)],
                       {"on_hand_qty", "on_hand_value"}, caption="Slow-moving and unused stock")

    worst_line = (f"The low point was {worst['due_month']:%B %Y} at {pct(worst['otd_pct'])}."
                  if worst else "")
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(company_name)}: plant report</title><style>{CSS}</style></head>
<body><div class="viz-root"><div class="wrap">
<h1>{_esc(company_name)}: plant report</h1>
<div class="sub">As of {as_of:%B %-d, %Y}. Built from an Epicor-style API with the epicor-toolkit
pipeline. All data is fictional.</div>
<div class="tiles">{tiles}</div>

<h2>On-time delivery by month</h2>
<p class="note">Share of order releases shipped in full by their promise date. {_esc(worst_line)}</p>
{otd_chart}
<details><summary>Show as a table</summary>{otd_table}</details>
{cust_table}

<h2>Job cost variance</h2>
<p class="note">Completed jobs, actual cost against the job's own estimate. Of the
{money(price_parts['total_var'])} over estimate in the last 6 months, {money(price_parts['price_var'])}
is material bought above standard cost, which is a standard cost update for
{price_parts['parts'] or 0} parts rather than a shop-floor problem. The parts below are the ones
where the shop floor is the issue.</p>
{var_table}

<h2>WIP aging</h2>
<p class="note">Released jobs not yet complete, by days since the job started, valued at cost so far.</p>
{wip_chart}
{stalled_table}

<h2>Labor efficiency, last 3 months</h2>
<p class="note">Earned hours (pieces x standard) divided by actual production hours. Below the line means
slower than standard, or a standard that is too tight.</p>
{eff_chart}
<details><summary>Show as a table</summary>{eff_table}</details>

<h2>Inventory turns</h2>
<p class="note">Plant turns are 12-month cost of goods shipped over average month-end inventory; by
class, turns use what each class consumed or shipped. Month-end balances are rebuilt from part
transactions because the ERP only keeps today's on-hand.</p>
{inv_table}
{slow_table}

<footer>Data pulled over {runs['requests']} API requests in {runs['runs']} extract run(s), with
{runs['retries']} retried after throttling or a server error. SQL for every number is in sql/reports.</footer>
</div><div id="tip"></div></div><script>{JS}</script></body></html>"""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out
