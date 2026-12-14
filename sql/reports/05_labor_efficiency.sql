-- Labor efficiency: earned hours / actual hours on production labor.
-- Earned hours = pieces reported x the operation's standard (hours per piece).
-- Above 100% means faster than standard. Setup is left out because it is
-- earned once per operation, not per piece.
-- Utilization = direct hours (setup + production) / all clocked hours.

CREATE OR REPLACE TABLE rpt_labor_efficiency_detail AS
SELECT l.labor_dtl_seq, l.emp_id, l.labor_date, date_trunc('month', l.labor_date)::DATE AS month,
       l.resource_grp_id, l.labor_type, l.job_num, l.opr_seq, l.labor_hrs, l.labor_qty,
       CASE WHEN l.labor_type = 'P' THEN l.labor_qty * o.prod_standard ELSE 0 END AS earned_hrs
FROM stg_labor l
LEFT JOIN stg_job_operations o
       ON o.job_num = l.job_num AND o.assembly_seq = l.assembly_seq AND o.opr_seq = l.opr_seq
WHERE l.labor_date < getvariable('as_of');

CREATE OR REPLACE TABLE rpt_labor_efficiency_monthly AS
SELECT month, resource_grp_id,
       round(sum(earned_hrs), 2) AS earned_hrs,
       round(sum(labor_hrs) FILTER (WHERE labor_type = 'P'), 2) AS production_hrs,
       round(sum(earned_hrs) / nullif(sum(labor_hrs) FILTER (WHERE labor_type = 'P'), 0), 4)
           AS efficiency,
       round(sum(labor_hrs) FILTER (WHERE labor_type IN ('P', 'S')), 2) AS direct_hrs,
       round(sum(labor_hrs) FILTER (WHERE labor_type = 'I'), 2) AS indirect_hrs,
       round(sum(labor_hrs) FILTER (WHERE labor_type IN ('P', 'S')) / nullif(sum(labor_hrs), 0), 4)
           AS utilization
FROM rpt_labor_efficiency_detail
WHERE month >= date_trunc('month', getvariable('as_of') - INTERVAL 12 MONTH)
GROUP BY ALL
ORDER BY month, resource_grp_id;

CREATE OR REPLACE TABLE rpt_labor_efficiency_employee AS
SELECT d.emp_id, e.employee_name, e.resource_grp_id AS home_group,
       round(sum(earned_hrs), 2) AS earned_hrs,
       round(sum(labor_hrs) FILTER (WHERE labor_type = 'P'), 2) AS production_hrs,
       round(sum(earned_hrs) / nullif(sum(labor_hrs) FILTER (WHERE labor_type = 'P'), 0), 4)
           AS efficiency,
       round(sum(labor_hrs) FILTER (WHERE labor_type IN ('P', 'S')) / nullif(sum(labor_hrs), 0), 4)
           AS utilization
FROM rpt_labor_efficiency_detail d
JOIN stg_employees e USING (emp_id)
WHERE d.labor_date >= getvariable('as_of') - INTERVAL 3 MONTH
GROUP BY ALL
HAVING sum(labor_hrs) FILTER (WHERE labor_type = 'P') > 0
ORDER BY efficiency;
