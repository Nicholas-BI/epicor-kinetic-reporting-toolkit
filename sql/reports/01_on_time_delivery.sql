-- On-time delivery (OTD).
-- A release counts when its promise date (ReqDate) falls before the as-of date.
-- It is on time when the full quantity shipped on or before the promise date plus
-- the grace days. Releases still not shipped in full are counted late, as past due.

CREATE OR REPLACE TABLE rpt_otd_release AS
WITH shipped AS (
    SELECT order_num, order_line, order_rel_num,
           sum(ship_qty) AS shipped_qty, min(ship_date) AS first_ship_date,
           max(ship_date) AS last_ship_date
    FROM stg_shipments
    WHERE ship_date < getvariable('as_of')
    GROUP BY ALL
)
SELECT r.order_num, r.order_line, r.order_rel_num, r.cust_num, c.customer_name, r.part_num,
       r.req_qty, r.req_qty * r.unit_price AS release_value, r.req_date,
       date_trunc('month', r.req_date)::DATE AS due_month,
       coalesce(s.shipped_qty, 0) AS shipped_qty, s.first_ship_date, s.last_ship_date,
       coalesce(s.shipped_qty, 0) >= r.req_qty AS shipped_in_full,
       coalesce(s.shipped_qty, 0) >= r.req_qty
         AND s.last_ship_date <= r.req_date + getvariable('otd_grace_days') AS on_time,
       CASE WHEN coalesce(s.shipped_qty, 0) < r.req_qty THEN 'Past due'
            WHEN s.last_ship_date <= r.req_date + getvariable('otd_grace_days') THEN 'On time'
            ELSE 'Shipped late' END AS status,
       CASE WHEN coalesce(s.shipped_qty, 0) < r.req_qty
                 THEN datediff('day', r.req_date, getvariable('as_of'))
            ELSE greatest(0, datediff('day', r.req_date, s.last_ship_date)) END AS days_late
FROM stg_order_releases r
JOIN stg_customers c USING (cust_num)
LEFT JOIN shipped s USING (order_num, order_line, order_rel_num)
WHERE r.req_date < getvariable('as_of');

CREATE OR REPLACE TABLE rpt_otd_monthly AS
SELECT due_month,
       count(*) AS releases_due,
       count(*) FILTER (WHERE on_time) AS releases_on_time,
       round(count(*) FILTER (WHERE on_time) / count(*), 4) AS otd_pct,
       round(sum(release_value), 2) AS value_due,
       round(sum(release_value) FILTER (WHERE on_time) / sum(release_value), 4) AS otd_value_pct,
       round(avg(days_late) FILTER (WHERE NOT on_time), 1) AS avg_days_late_when_late
FROM rpt_otd_release
WHERE due_month >= date_trunc('month', getvariable('as_of') - INTERVAL 12 MONTH)
GROUP BY due_month
ORDER BY due_month;

CREATE OR REPLACE TABLE rpt_otd_customer AS
SELECT d.cust_num, d.customer_name,
       count(*) AS releases_due,
       count(*) FILTER (WHERE d.on_time) AS releases_on_time,
       round(count(*) FILTER (WHERE d.on_time) / count(*), 4) AS otd_pct,
       count(*) FILTER (WHERE d.status = 'Past due') AS past_due_now,
       round(avg(d.days_late) FILTER (WHERE NOT d.on_time), 1) AS avg_days_late_when_late,
       round(median(datediff('day', o.order_date, d.req_date)), 0) AS median_lead_days
FROM rpt_otd_release d
JOIN stg_order_releases o USING (order_num, order_line, order_rel_num)
WHERE d.req_date >= getvariable('as_of') - INTERVAL 12 MONTH
GROUP BY ALL
ORDER BY otd_pct, releases_due DESC;
