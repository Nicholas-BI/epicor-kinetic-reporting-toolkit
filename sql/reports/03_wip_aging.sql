-- WIP aging: every released job that is not complete as of the report date,
-- what it has cost so far, where it is in its routing, and how long since
-- anyone clocked labor on it.

CREATE OR REPLACE TABLE rpt_wip_aging AS
WITH lbr AS (
    SELECT job_num, sum(labor_cost + burden_cost) AS labor_burden_to_date,
           max(labor_date) AS last_labor_date
    FROM stg_labor WHERE job_num IS NOT NULL AND labor_date < getvariable('as_of')
    GROUP BY job_num
),
mtl AS (
    SELECT job_num, sum(tran_qty * mtl_unit_cost) AS material_to_date
    FROM stg_part_tran
    WHERE tran_type = 'STK-MTL' AND job_num IS NOT NULL AND tran_date < getvariable('as_of')
    GROUP BY job_num
),
ops AS (
    SELECT job_num, count(*) AS ops_total, count(*) FILTER (WHERE op_complete) AS ops_done,
           arg_min(op_code, opr_seq) FILTER (WHERE NOT op_complete) AS current_op
    FROM stg_job_operations GROUP BY job_num
),
open_jobs AS (
    SELECT j.*, datediff('day', j.start_date, getvariable('as_of')) AS days_open
    FROM stg_jobs j
    WHERE j.released AND NOT j.complete AND j.start_date < getvariable('as_of')
)
SELECT j.job_num, j.part_num, p.description, j.prod_qty, j.start_date, j.req_due_date,
       j.days_open,
       CASE WHEN j.days_open <= 15 THEN '0-15 days' WHEN j.days_open <= 30 THEN '16-30 days'
            WHEN j.days_open <= 60 THEN '31-60 days' ELSE 'Over 60 days' END AS age_bucket,
       o.ops_done, o.ops_total, o.current_op,
       round(coalesce(l.labor_burden_to_date, 0), 2) AS labor_burden_to_date,
       round(coalesce(m.material_to_date, 0), 2) AS material_to_date,
       round(coalesce(l.labor_burden_to_date, 0) + coalesce(m.material_to_date, 0), 2) AS wip_value,
       l.last_labor_date,
       datediff('day', coalesce(l.last_labor_date, j.start_date), getvariable('as_of'))
           AS days_since_labor,
       greatest(0, datediff('day', j.req_due_date, getvariable('as_of'))) AS days_past_due,
       datediff('day', coalesce(l.last_labor_date, j.start_date), getvariable('as_of')) > 21
           AS stalled,
       j.comment
FROM open_jobs j
JOIN stg_parts p USING (part_num)
LEFT JOIN lbr l USING (job_num)
LEFT JOIN mtl m USING (job_num)
LEFT JOIN ops o USING (job_num)
ORDER BY j.days_open DESC;

CREATE OR REPLACE TABLE rpt_wip_aging_summary AS
SELECT age_bucket,
       count(*) AS jobs,
       round(sum(wip_value), 2) AS wip_value,
       count(*) FILTER (WHERE stalled) AS stalled_jobs,
       count(*) FILTER (WHERE days_past_due > 0) AS past_due_jobs
FROM rpt_wip_aging
GROUP BY age_bucket
ORDER BY CASE age_bucket WHEN '0-15 days' THEN 1 WHEN '16-30 days' THEN 2
                         WHEN '31-60 days' THEN 3 ELSE 4 END;
