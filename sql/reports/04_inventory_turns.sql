-- Inventory turns over the trailing 12 months, valued at standard cost.
-- Kinetic keeps current on-hand, not history, so month-end balances are rebuilt
-- by walking back from today's on-hand through the part transactions:
--   balance at a cutoff = on-hand now - net movement on or after the cutoff.
-- Usage = stock that went out to jobs (STK-MTL) or customers (STK-CUS).
-- Turns = 12-month usage value / average month-end inventory value.

CREATE OR REPLACE TABLE rpt_inventory_month_end AS
WITH cutoffs AS (
    SELECT (date_trunc('month', getvariable('as_of')) - to_months(k))::DATE AS cutoff
    FROM range(0, 12) t(k)
),
parts AS (
    SELECT part_num FROM stg_on_hand
    UNION SELECT DISTINCT part_num FROM stg_part_tran
),
now_qty AS (
    SELECT part_num, sum(on_hand_qty) AS on_hand_qty FROM stg_on_hand GROUP BY part_num
)
SELECT pt.part_num, (c.cutoff - INTERVAL 1 DAY)::DATE AS month_end,
       coalesce(n.on_hand_qty, 0)
         - coalesce((SELECT sum(t.signed_qty) FROM stg_part_tran t
                     WHERE t.part_num = pt.part_num AND t.tran_date >= c.cutoff
                       AND t.tran_date < getvariable('as_of')), 0) AS on_hand_qty
FROM parts pt CROSS JOIN cutoffs c
LEFT JOIN now_qty n USING (part_num);

CREATE OR REPLACE TABLE rpt_inventory_turns AS
WITH avg_inv AS (
    SELECT part_num, avg(on_hand_qty) AS avg_qty FROM rpt_inventory_month_end GROUP BY part_num
),
usage AS (
    SELECT part_num, -sum(signed_qty) AS usage_qty
    FROM stg_part_tran
    WHERE tran_type IN ('STK-MTL', 'STK-CUS')
      AND tran_date >= getvariable('as_of') - INTERVAL 12 MONTH
      AND tran_date < getvariable('as_of')
    GROUP BY part_num
),
last_move AS (
    SELECT part_num, max(tran_date) AS last_movement
    FROM stg_part_tran WHERE tran_type <> 'ADJ-QTY' AND tran_date < getvariable('as_of')
    GROUP BY part_num
),
now_qty AS (
    SELECT part_num, sum(on_hand_qty) AS on_hand_qty FROM stg_on_hand GROUP BY part_num
),
base AS (
    SELECT p.part_num, p.description, p.class_id, p.type_code, p.std_cost,
           coalesce(n.on_hand_qty, 0) AS on_hand_qty,
           coalesce(n.on_hand_qty, 0) * p.std_cost AS on_hand_value,
           coalesce(a.avg_qty, 0) * p.std_cost AS avg_inventory_value,
           coalesce(u.usage_qty, 0) * p.std_cost AS usage_value_12m,
           lm.last_movement
    FROM stg_parts p
    LEFT JOIN avg_inv a USING (part_num)
    LEFT JOIN usage u USING (part_num)
    LEFT JOIN last_move lm USING (part_num)
    LEFT JOIN now_qty n USING (part_num)
)
SELECT part_num, description, class_id, type_code, round(std_cost, 4) AS std_cost,
       on_hand_qty, round(on_hand_value, 2) AS on_hand_value,
       round(avg_inventory_value, 2) AS avg_inventory_value,
       round(usage_value_12m, 2) AS usage_value_12m,
       round(usage_value_12m / nullif(avg_inventory_value, 0), 2) AS turns,
       round(on_hand_value / nullif(usage_value_12m / 365, 0), 0) AS days_on_hand,
       last_movement,
       CASE WHEN on_hand_qty > 0 AND usage_value_12m = 0 THEN 'No usage in 12 months'
            WHEN on_hand_value / nullif(usage_value_12m / 365, 0) > 180 THEN 'Over 180 days on hand'
            ELSE '' END AS flag
FROM base
WHERE avg_inventory_value > 0 OR on_hand_qty > 0 OR usage_value_12m > 0
ORDER BY on_hand_value DESC;

-- Plant-level turns use cost of goods shipped (STK-CUS at standard) over all
-- inventory. Adding raw-material usage here would count the same steel twice:
-- once when it goes into a job and again when the finished part ships.
CREATE OR REPLACE TABLE rpt_inventory_turns_plant AS
SELECT round(sum(usage_value_12m) FILTER (WHERE type_code = 'M'), 2) AS cogs_12m,
       round(sum(avg_inventory_value), 2) AS avg_inventory_value,
       round(sum(on_hand_value), 2) AS on_hand_value,
       round(sum(usage_value_12m) FILTER (WHERE type_code = 'M')
             / nullif(sum(avg_inventory_value), 0), 2) AS turns,
       round(sum(on_hand_value) FILTER (WHERE flag <> ''), 2) AS flagged_value
FROM rpt_inventory_turns;

CREATE OR REPLACE TABLE rpt_inventory_turns_class AS
SELECT class_id,
       count(*) AS parts,
       round(sum(on_hand_value), 2) AS on_hand_value,
       round(sum(avg_inventory_value), 2) AS avg_inventory_value,
       round(sum(usage_value_12m), 2) AS usage_value_12m,
       round(sum(usage_value_12m) / nullif(sum(avg_inventory_value), 0), 2) AS turns,
       count(*) FILTER (WHERE flag <> '') AS flagged_parts,
       round(sum(on_hand_value) FILTER (WHERE flag <> ''), 2) AS flagged_value
FROM rpt_inventory_turns
GROUP BY class_id
ORDER BY on_hand_value DESC;
