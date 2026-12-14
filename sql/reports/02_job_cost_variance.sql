-- Job cost variance: estimate vs actual for every completed job.
-- Estimates come from the job's operations (hours x resource group rates) and
-- materials (required qty x estimated unit cost). Actuals come from labor detail
-- and the material issues (STK-MTL) posted to the job.
-- Positive variance = the job cost more than planned.

CREATE OR REPLACE TABLE rpt_job_cost AS
WITH est_ops AS (
    SELECT o.job_num,
           sum(o.est_setup_hrs + o.est_prod_hrs) AS est_hrs,
           sum((o.est_setup_hrs + o.est_prod_hrs) * rg.labor_rate) AS est_labor,
           sum((o.est_setup_hrs + o.est_prod_hrs) * rg.burden_rate) AS est_burden
    FROM stg_job_operations o
    JOIN stg_resource_groups rg USING (resource_grp_id)
    GROUP BY o.job_num
),
-- Material variance splits in two: usage (more or less material than the
-- estimate, at estimated cost) and price (paid a different unit cost).
issues AS (
    SELECT job_num, part_num, sum(tran_qty) AS issued_qty,
           sum(tran_qty * mtl_unit_cost) AS issued_cost
    FROM stg_part_tran WHERE tran_type = 'STK-MTL' AND job_num IS NOT NULL
    GROUP BY ALL
),
est_mtl AS (
    SELECT m.job_num,
           sum(m.required_qty * m.est_unit_cost) AS est_material,
           sum((coalesce(i.issued_qty, 0) - m.required_qty) * m.est_unit_cost) AS mtl_usage_var,
           sum(coalesce(i.issued_cost, 0) - coalesce(i.issued_qty, 0) * m.est_unit_cost)
               AS mtl_price_var
    FROM stg_job_materials m
    LEFT JOIN issues i USING (job_num, part_num)
    GROUP BY m.job_num
),
act_lbr AS (
    SELECT job_num, sum(labor_hrs) AS act_hrs, sum(labor_cost) AS act_labor,
           sum(burden_cost) AS act_burden
    FROM stg_labor WHERE job_num IS NOT NULL GROUP BY job_num
),
act_mtl AS (
    SELECT job_num, sum(tran_qty * mtl_unit_cost) AS act_material
    FROM stg_part_tran WHERE tran_type = 'STK-MTL' AND job_num IS NOT NULL GROUP BY job_num
)
SELECT j.job_num, j.part_num, p.class_id, j.prod_qty, j.start_date, j.completion_date,
       round(e.est_hrs, 2) AS est_hrs, round(coalesce(a.act_hrs, 0), 2) AS act_hrs,
       round(e.est_labor, 2) AS est_labor, round(coalesce(a.act_labor, 0), 2) AS act_labor,
       round(e.est_burden, 2) AS est_burden, round(coalesce(a.act_burden, 0), 2) AS act_burden,
       round(coalesce(m.est_material, 0), 2) AS est_material,
       round(coalesce(am.act_material, 0), 2) AS act_material,
       round(coalesce(m.mtl_usage_var, 0), 2) AS mtl_usage_var,
       round(coalesce(m.mtl_price_var, 0), 2) AS mtl_price_var,
       round(e.est_labor + e.est_burden + coalesce(m.est_material, 0), 2) AS est_total,
       round(coalesce(a.act_labor, 0) + coalesce(a.act_burden, 0)
             + coalesce(am.act_material, 0), 2) AS act_total
FROM stg_jobs j
JOIN stg_parts p USING (part_num)
JOIN est_ops e USING (job_num)
LEFT JOIN est_mtl m USING (job_num)
LEFT JOIN act_lbr a USING (job_num)
LEFT JOIN act_mtl am USING (job_num)
WHERE j.complete AND j.completion_date < getvariable('as_of');

CREATE OR REPLACE TABLE rpt_job_cost_variance AS
SELECT *,
       round(act_labor + act_burden - est_labor - est_burden, 2) AS labor_burden_var,
       round(act_material - est_material, 2) AS material_var,
       round(act_total - est_total, 2) AS total_var,
       round((act_total - est_total) / nullif(est_total, 0), 4) AS total_var_pct,
       round((act_hrs - est_hrs) / nullif(est_hrs, 0), 4) AS hours_var_pct,
       CASE WHEN abs(act_labor + act_burden - est_labor - est_burden)
                 >= abs(act_material - est_material) THEN 'Labor and burden'
            ELSE 'Material' END AS main_driver
FROM rpt_job_cost
ORDER BY total_var DESC;

-- Where the hours went, by part and operation, over the last six months of
-- completed jobs. This is what points at a routing standard that is wrong.
CREATE OR REPLACE TABLE rpt_cost_variance_part_op AS
WITH jobs AS (
    SELECT job_num, part_num FROM rpt_job_cost
    WHERE completion_date >= getvariable('as_of') - INTERVAL 6 MONTH
),
act AS (
    SELECT job_num, opr_seq, sum(labor_hrs) AS act_hrs
    FROM stg_labor WHERE job_num IS NOT NULL GROUP BY ALL
)
SELECT jb.part_num, o.op_code,
       count(DISTINCT o.job_num) AS jobs,
       round(sum(o.est_setup_hrs + o.est_prod_hrs), 2) AS est_hrs,
       round(sum(coalesce(a.act_hrs, 0)), 2) AS act_hrs,
       round(sum(coalesce(a.act_hrs, 0)) / nullif(sum(o.est_setup_hrs + o.est_prod_hrs), 0) - 1, 4)
           AS hours_var_pct,
       count(*) FILTER (WHERE coalesce(a.act_hrs, 0)
                        > 1.15 * (o.est_setup_hrs + o.est_prod_hrs)) AS jobs_over_15pct
FROM jobs jb
JOIN stg_job_operations o USING (job_num)
LEFT JOIN act a USING (job_num, opr_seq)
GROUP BY ALL
ORDER BY hours_var_pct DESC;

CREATE OR REPLACE TABLE rpt_cost_variance_part AS
WITH recent AS (
    SELECT * FROM rpt_job_cost_variance
    WHERE completion_date >= getvariable('as_of') - INTERVAL 6 MONTH
),
worst_op AS (
    SELECT part_num, arg_max(op_code, hours_var_pct) AS worst_op,
           max(hours_var_pct) AS worst_op_var_pct,
           arg_max(jobs_over_15pct, hours_var_pct) AS worst_op_jobs_over
    FROM rpt_cost_variance_part_op GROUP BY part_num
)
SELECT r.part_num, p.description, p.class_id,
       count(*) AS jobs,
       round(sum(est_total), 2) AS est_total, round(sum(act_total), 2) AS act_total,
       round(sum(total_var), 2) AS total_var,
       round(sum(total_var) / nullif(sum(est_total), 0), 4) AS total_var_pct,
       round(sum(act_hrs) / nullif(sum(est_hrs), 0) - 1, 4) AS hours_var_pct,
       round(sum(material_var) / nullif(sum(est_material), 0), 4) AS material_var_pct,
       round(sum(mtl_usage_var) / nullif(sum(est_material), 0), 4) AS mtl_usage_var_pct,
       round(sum(mtl_price_var) / nullif(sum(est_material), 0), 4) AS mtl_price_var_pct,
       round(sum(mtl_usage_var), 2) AS mtl_usage_var,
       round(sum(mtl_price_var), 2) AS mtl_price_var,
       w.worst_op, round(w.worst_op_var_pct, 4) AS worst_op_var_pct,
       CASE WHEN w.worst_op_var_pct >= 0.15 AND w.worst_op_jobs_over >= 3
                 THEN 'Review ' || w.worst_op || ' standard'
            WHEN sum(mtl_usage_var) / nullif(sum(est_material), 0) >= 0.04
                 THEN 'Review scrap on material'
            WHEN sum(mtl_price_var) / nullif(sum(est_material), 0) >= 0.05
                 THEN 'Update material standard cost'
            ELSE '' END AS action
FROM recent r
JOIN stg_parts p USING (part_num)
LEFT JOIN worst_op w USING (part_num)
GROUP BY r.part_num, p.description, p.class_id, w.worst_op, w.worst_op_var_pct,
         w.worst_op_jobs_over
ORDER BY total_var DESC;
