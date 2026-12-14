-- Guards: each query must return zero rows, or the report run stops before
-- anything is exported. They protect the reports, not the source data.

-- name: shipment_over_release
-- Shipped more than the release asked for.
SELECT order_num, order_line, order_rel_num, req_qty, shipped_qty
FROM rpt_otd_release WHERE shipped_qty > req_qty;

-- name: shipment_without_release
-- A shipment line points at an order release that does not exist.
SELECT s.pack_num, s.order_num, s.order_line, s.order_rel_num
FROM stg_shipments s
LEFT JOIN stg_order_releases r USING (order_num, order_line, order_rel_num)
WHERE r.order_num IS NULL;

-- name: labor_rollup_mismatch
-- The hours rolled up on the operation don't match the labor detail behind them.
SELECT o.job_num, o.opr_seq, o.act_setup_hrs + o.act_prod_hrs AS rolled_up,
       coalesce(sum(l.labor_hrs), 0) AS detail
FROM stg_job_operations o
LEFT JOIN stg_labor l ON l.job_num = o.job_num AND l.opr_seq = o.opr_seq
GROUP BY o.job_num, o.opr_seq, o.act_setup_hrs, o.act_prod_hrs
HAVING abs(o.act_setup_hrs + o.act_prod_hrs - coalesce(sum(l.labor_hrs), 0)) > 0.05;

-- name: negative_month_end_inventory
-- Rebuilt month-end balance below zero: transactions and on-hand don't agree.
SELECT part_num, month_end, on_hand_qty FROM rpt_inventory_month_end WHERE on_hand_qty < -0.001;

-- name: duplicate_release_keys
-- The order release BAQ returned the same release twice.
SELECT order_num, order_line, order_rel_num, count(*) AS n
FROM stg_order_releases GROUP BY ALL HAVING count(*) > 1;
