-- =============================================================================
-- Zippto Night Owl Analytics — Canonical SQL Pipeline & 12 Business Questions
-- Engine: DuckDB SQL (ANSI-compliant with DuckDB date/CSV helpers)
-- Data source: Zippto Night Owl v1.1 (16 weeks: 2026-08-03 to 2026-11-22 IST)
-- Launch date: 2026-09-28 00:00:00 IST (Week 9)
-- Night window: 00:00:00 <= IST time < 04:00:00 (hour_ist IN (0, 1, 2, 3))
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 0. LOAD RAW TABLES (paths parameterized when executed via Python/DuckDB)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW raw_orders AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/orders.csv', types={'order_id': 'VARCHAR', 'promo_code': 'VARCHAR', 'created_at': 'VARCHAR', 'is_test': 'BOOLEAN'});

CREATE OR REPLACE VIEW dim_stores AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/stores.csv');

CREATE OR REPLACE VIEW dim_customers AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/customers.csv');

CREATE OR REPLACE VIEW dim_riders AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/riders.csv');

CREATE OR REPLACE VIEW dim_experiment AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/experiment_assignment.csv');

CREATE OR REPLACE VIEW cost_rider_by_hour AS
SELECT * FROM read_csv_auto('{{DATA_DIR}}/cost_rider_by_hour.csv');

-- Cost sheet constants (from cost_sheet.json):
--   gross_margin_on_goods                 = 0.22
--   packaging_cost_per_order              = 7.00 INR
--   night_store_cost_per_store_per_night  = 2300.00 INR

-- -----------------------------------------------------------------------------
-- 1. STANDARDIZE TIMESTAMPS (UTC -> IST) & CITY SPELLINGS, THEN DEDUPLICATE
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE orders_standardized AS
SELECT
    order_id,
    customer_id,
    store_id,
    rider_id,
    CASE
        WHEN LOWER(TRIM(city)) IN ('bengaluru', 'bangalore', 'blr') THEN 'Bengaluru'
        WHEN LOWER(TRIM(city)) IN ('mumbai', 'bombay') THEN 'Mumbai'
        WHEN LOWER(TRIM(city)) IN ('gurugram', 'gurgaon') THEN 'Gurugram'
        WHEN LOWER(TRIM(city)) IN ('hyderabad', 'hyd') THEN 'Hyderabad'
        ELSE TRIM(city)
    END AS city,
    CASE
        WHEN source_system = 'legacy_pos' OR created_at LIKE '%Z'
            THEN CAST(strptime(created_at, '%Y-%m-%dT%H:%M:%SZ') AS TIMESTAMP) + INTERVAL 330 MINUTE
        ELSE CAST(strptime(created_at, '%Y-%m-%d %H:%M:%S') AS TIMESTAMP)
    END AS created_at_ist,
    (source_system = 'legacy_pos' OR created_at LIKE '%Z') AS is_utc_raw,
    source_system,
    status,
    CAST(gmv AS DOUBLE) AS gmv,
    CAST(discount AS DOUBLE) AS discount,
    CAST(delivery_fee AS DOUBLE) AS delivery_fee,
    NULLIF(TRIM(COALESCE(promo_code, '')), '') AS promo_code,
    CAST(promised_minutes AS INTEGER) AS promised_minutes,
    CAST(delivered_minutes AS DOUBLE) AS delivered_minutes,
    is_test
FROM raw_orders;

-- Deduplicate on order_id (preferring 'app' IST record when both systems logged the order;
-- audit confirmed 0 IST timestamp mismatches and 0 canonical city mismatches across duplicates).
CREATE OR REPLACE TABLE orders_dedup AS
SELECT * EXCLUDE (rn)
FROM (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY
                CASE WHEN source_system = 'app' THEN 0 ELSE 1 END,
                created_at_ist
        ) AS rn
    FROM orders_standardized
)
WHERE rn = 1;

-- Separate cleaned refunds (non-test, linked to parent order via stripping '-R')
CREATE OR REPLACE TABLE refunds_clean AS
SELECT
    REGEXP_REPLACE(order_id, '-R$', '') AS order_id,
    ABS(gmv) AS refund_gmv,
    created_at_ist AS refund_created_at_ist
FROM orders_dedup
WHERE status = 'REFUNDED'
  AND NOT is_test;

-- Canonical cleaned DELIVERED orders table enriched with refunds, dims, costs, and flags
CREATE OR REPLACE TABLE orders_clean AS
SELECT
    o.order_id,
    o.customer_id,
    o.store_id,
    o.rider_id,
    o.city,
    o.created_at_ist,
    CAST(o.created_at_ist AS DATE) AS order_date_ist,
    EXTRACT(HOUR FROM o.created_at_ist)::INTEGER AS hour_ist,
    CASE WHEN EXTRACT(HOUR FROM o.created_at_ist) < 4 THEN TRUE ELSE FALSE END AS is_night,
    CASE WHEN EXTRACT(HOUR FROM o.created_at_ist) < 4 THEN 'night' ELSE 'day' END AS daypart,
    CASE WHEN o.created_at_ist >= TIMESTAMP '2026-09-28 00:00:00' THEN TRUE ELSE FALSE END AS is_since_launch,
    (DATE_DIFF('day', DATE '2026-08-03', CAST(o.created_at_ist AS DATE)) // 7 + 1)::INTEGER AS week_num,
    o.source_system,
    o.gmv,
    o.discount,
    o.delivery_fee,
    o.promo_code,
    o.promised_minutes,
    o.delivered_minutes,
    (o.delivered_minutes <= o.promised_minutes) AS is_on_time,
    COALESCE(r.refund_gmv, 0.0) AS refund_gmv,
    (r.refund_gmv IS NOT NULL) AS is_refunded,
    o.gmv - COALESCE(r.refund_gmv, 0.0) AS net_gmv,
    s.night_enabled,
    c.signup_date,
    e.experiment_group,
    cr.rider_cost_per_order AS rider_cost,
    7.0 AS packaging_cost,
    0.22 * (o.gmv - o.discount) + o.delivery_fee AS net_revenue
FROM orders_dedup o
LEFT JOIN refunds_clean r
    ON o.order_id = r.order_id
LEFT JOIN dim_stores s
    ON o.store_id = s.store_id
LEFT JOIN dim_customers c
    ON o.customer_id = c.customer_id
LEFT JOIN dim_experiment e
    ON o.customer_id = e.customer_id
LEFT JOIN cost_rider_by_hour cr
    ON EXTRACT(HOUR FROM o.created_at_ist)::INTEGER = cr.hour
WHERE o.status = 'DELIVERED'
  AND NOT o.is_test;

-- Full store-night spine for night-enabled stores across every night since launch
-- (handles store-nights with zero orders cleanly)
CREATE OR REPLACE TABLE night_store_nights AS
WITH date_spine AS (
    SELECT CAST(d AS DATE) AS night_date
    FROM generate_series(
        DATE '2026-09-28',
        (SELECT MAX(order_date_ist) FROM orders_clean WHERE is_since_launch),
        INTERVAL 1 DAY
    ) AS t(d)
),
store_spine AS (
    SELECT store_id, city
    FROM dim_stores
    WHERE night_enabled = TRUE
),
night_orders_agg AS (
    SELECT
        store_id,
        order_date_ist AS night_date,
        COUNT(*) AS order_count,
        SUM(net_revenue) AS net_revenue,
        SUM(rider_cost) AS rider_cost,
        SUM(packaging_cost) AS packaging_cost,
        SUM(gmv) AS gmv,
        SUM(refund_gmv) AS refund_gmv,
        SUM(discount) AS discount,
        SUM(delivery_fee) AS delivery_fee
    FROM orders_clean
    WHERE is_since_launch AND is_night
    GROUP BY 1, 2
)
SELECT
    ss.store_id,
    ss.city,
    ds.night_date,
    COALESCE(noa.order_count, 0) AS order_count,
    COALESCE(noa.net_revenue, 0.0) AS net_revenue,
    COALESCE(noa.rider_cost, 0.0) AS rider_cost,
    COALESCE(noa.packaging_cost, 0.0) AS packaging_cost,
    2300.0 AS night_store_cost,
    COALESCE(noa.gmv, 0.0) AS gmv,
    COALESCE(noa.refund_gmv, 0.0) AS refund_gmv,
    COALESCE(noa.discount, 0.0) AS discount,
    COALESCE(noa.delivery_fee, 0.0) AS delivery_fee
FROM store_spine ss
CROSS JOIN date_spine ds
LEFT JOIN night_orders_agg noa
    ON ss.store_id = noa.store_id
   AND ds.night_date = noa.night_date;


-- =============================================================================
-- THE 12 BUSINESS QUESTIONS
-- =============================================================================

-- Q1: How many delivered orders are there after cleaning (all 16 weeks)?
-- QUERY_NAME: q01_delivered_orders
SELECT
    COUNT(*) AS delivered_orders_all_16_weeks
FROM orders_clean;

-- Q2: Net GMV (GMV minus refunds) by city since launch, ranked.
-- QUERY_NAME: q02_net_gmv_by_city
SELECT
    RANK() OVER (ORDER BY SUM(gmv - refund_gmv) DESC) AS rank,
    city,
    COUNT(*) AS delivered_orders,
    ROUND(SUM(gmv), 2) AS gross_gmv_inr,
    ROUND(SUM(refund_gmv), 2) AS refunded_gmv_inr,
    ROUND(SUM(gmv - refund_gmv), 2) AS net_gmv_inr
FROM orders_clean
WHERE is_since_launch
GROUP BY city
ORDER BY rank;

-- Q3: Share of orders since launch that are night orders (%).
-- QUERY_NAME: q03_night_order_share
SELECT
    SUM(CASE WHEN is_night THEN 1 ELSE 0 END) AS night_orders,
    COUNT(*) AS total_orders_since_launch,
    ROUND(100.0 * SUM(CASE WHEN is_night THEN 1 ELSE 0 END) / COUNT(*), 4) AS night_order_share_pct
FROM orders_clean
WHERE is_since_launch;

-- Q4: Average order value (GMV) of night and of day orders since launch.
-- QUERY_NAME: q04_aov_night_vs_day
SELECT
    daypart,
    COUNT(*) AS orders,
    ROUND(AVG(gmv), 2) AS avg_order_value_gmv_inr,
    ROUND(MEDIAN(gmv), 2) AS median_order_value_gmv_inr,
    ROUND(AVG(gmv - discount), 2) AS avg_net_basket_inr
FROM orders_clean
WHERE is_since_launch
GROUP BY daypart
ORDER BY daypart DESC;

-- Q5: On-time % (delivered within the promised minutes) for night and day orders since launch.
-- QUERY_NAME: q05_on_time_pct
SELECT
    daypart,
    COUNT(*) AS orders,
    SUM(CASE WHEN is_on_time THEN 1 ELSE 0 END) AS on_time_orders,
    ROUND(100.0 * AVG(CASE WHEN is_on_time THEN 1.0 ELSE 0.0 END), 4) AS on_time_pct,
    ROUND(AVG(promised_minutes), 2) AS avg_promised_min,
    ROUND(AVG(delivered_minutes), 2) AS avg_delivered_min
FROM orders_clean
WHERE is_since_launch
GROUP BY daypart
ORDER BY daypart DESC;

-- Q6: Contribution margin per order for night and day orders since launch
-- (net revenue after discounts, minus rider cost, packaging and night store cost,
--  including store-nights with no orders).
-- QUERY_NAME: q06_contribution_margin
WITH night_cm AS (
    SELECT
        'night' AS daypart,
        SUM(order_count) AS orders,
        SUM(net_revenue) AS total_net_revenue,
        SUM(rider_cost) AS total_rider_cost,
        SUM(packaging_cost) AS total_packaging_cost,
        SUM(night_store_cost) AS total_night_store_cost,
        COUNT(*) AS total_store_nights,
        SUM(CASE WHEN order_count = 0 THEN 1 ELSE 0 END) AS zero_order_store_nights
    FROM night_store_nights
),
day_cm AS (
    SELECT
        'day' AS daypart,
        COUNT(*) AS orders,
        SUM(net_revenue) AS total_net_revenue,
        SUM(rider_cost) AS total_rider_cost,
        SUM(packaging_cost) AS total_packaging_cost,
        0.0 AS total_night_store_cost,
        0 AS total_store_nights,
        0 AS zero_order_store_nights
    FROM orders_clean
    WHERE is_since_launch AND NOT is_night
)
SELECT
    daypart,
    orders,
    ROUND(total_net_revenue / orders, 2) AS net_rev_per_order,
    ROUND(total_rider_cost / orders, 2) AS rider_cost_per_order,
    ROUND(total_packaging_cost / orders, 2) AS packaging_per_order,
    ROUND(total_night_store_cost / orders, 2) AS night_store_cost_per_order,
    ROUND((total_net_revenue - total_rider_cost - total_packaging_cost - total_night_store_cost), 2) AS total_cm_inr,
    ROUND((total_net_revenue - total_rider_cost - total_packaging_cost - total_night_store_cost) / orders, 2) AS cm_per_order_inr,
    total_store_nights,
    zero_order_store_nights
FROM (
    SELECT * FROM night_cm
    UNION ALL
    SELECT * FROM day_cm
)
ORDER BY daypart DESC;

-- Q7: Which city has the most negative contribution margin per night order?
-- QUERY_NAME: q07_worst_cm_city_night
SELECT
    city,
    SUM(order_count) AS night_orders,
    COUNT(*) AS store_nights,
    ROUND(SUM(gmv) / NULLIF(SUM(order_count), 0), 2) AS aov_gmv,
    ROUND(SUM(net_revenue) / NULLIF(SUM(order_count), 0), 2) AS net_rev_per_order,
    ROUND(SUM(rider_cost) / NULLIF(SUM(order_count), 0), 2) AS rider_cost_per_order,
    ROUND(SUM(packaging_cost) / NULLIF(SUM(order_count), 0), 2) AS packaging_per_order,
    ROUND(SUM(night_store_cost) / NULLIF(SUM(order_count), 0), 2) AS store_cost_per_order,
    ROUND((SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost) - SUM(night_store_cost)), 2) AS total_night_cm_inr,
    ROUND((SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost) - SUM(night_store_cost)) / NULLIF(SUM(order_count), 0), 2) AS cm_per_night_order_inr
FROM night_store_nights
GROUP BY city
ORDER BY cm_per_night_order_inr ASC;

-- Q8: Night repeat rate: of customers with at least one night order since launch,
-- what % placed 2 or more?
-- QUERY_NAME: q08_night_repeat_rate
WITH cust_night AS (
    SELECT
        customer_id,
        COUNT(*) AS night_order_count
    FROM orders_clean
    WHERE is_since_launch AND is_night
    GROUP BY customer_id
)
SELECT
    COUNT(*) AS night_customers,
    SUM(CASE WHEN night_order_count >= 2 THEN 1 ELSE 0 END) AS repeat_night_customers,
    ROUND(100.0 * SUM(CASE WHEN night_order_count >= 2 THEN 1 ELSE 0 END) / COUNT(*), 4) AS night_repeat_rate_pct,
    ROUND(AVG(night_order_count), 4) AS avg_night_orders_per_night_customer
FROM cust_night;

-- Q9: Refund rate (refunded GMV as % of GMV) for night and day orders since launch.
-- QUERY_NAME: q09_refund_rate
SELECT
    daypart,
    COUNT(*) AS orders,
    SUM(CASE WHEN is_refunded THEN 1 ELSE 0 END) AS refunded_orders,
    ROUND(100.0 * SUM(CASE WHEN is_refunded THEN 1 ELSE 0 END) / COUNT(*), 4) AS order_refund_incidence_pct,
    ROUND(SUM(gmv), 2) AS gross_gmv_inr,
    ROUND(SUM(refund_gmv), 2) AS refunded_gmv_inr,
    ROUND(100.0 * SUM(refund_gmv) / SUM(gmv), 4) AS gmv_refund_rate_pct
FROM orders_clean
WHERE is_since_launch
GROUP BY daypart
ORDER BY daypart DESC;

-- Q10: How many duplicate order rows did you remove?
-- QUERY_NAME: q10_duplicates_removed
SELECT
    (SELECT COUNT(*) FROM raw_orders) AS raw_rows,
    (SELECT COUNT(*) FROM orders_dedup) AS unique_order_id_rows,
    (SELECT COUNT(*) FROM raw_orders) - (SELECT COUNT(*) FROM orders_dedup) AS duplicate_rows_removed_total,
    (SELECT COUNT(*) FROM raw_orders WHERE status = 'DELIVERED')
        - (SELECT COUNT(*) FROM orders_dedup WHERE status = 'DELIVERED') AS duplicate_delivered_rows,
    (SELECT COUNT(*) FROM raw_orders WHERE status = 'REFUNDED')
        - (SELECT COUNT(*) FROM orders_dedup WHERE status = 'REFUNDED') AS duplicate_refund_rows,
    (SELECT COUNT(*) FROM raw_orders WHERE status = 'CANCELLED')
        - (SELECT COUNT(*) FROM orders_dedup WHERE status = 'CANCELLED') AS duplicate_cancelled_rows;

-- Q11: How many raw rows have timestamps stamped in UTC?
-- QUERY_NAME: q11_raw_utc_rows
SELECT
    COUNT(*) AS raw_rows_in_utc,
    SUM(CASE WHEN source_system = 'legacy_pos' THEN 1 ELSE 0 END) AS legacy_pos_rows,
    SUM(CASE WHEN created_at LIKE '%Z' THEN 1 ELSE 0 END) AS iso_z_rows,
    ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM raw_orders), 2) AS pct_of_raw_rows
FROM raw_orders
WHERE source_system = 'legacy_pos' OR created_at LIKE '%Z';

-- Q12: Experiment: night orders per assigned user in free_delivery vs control since launch, and % lift.
-- QUERY_NAME: q12_experiment_lift
WITH group_metrics AS (
    SELECT
        e.experiment_group,
        COUNT(DISTINCT e.customer_id) AS assigned_users,
        COUNT(o.order_id) AS night_orders,
        COUNT(DISTINCT o.customer_id) AS night_ordering_users,
        COUNT(o.order_id) * 1.0 / COUNT(DISTINCT e.customer_id) AS night_orders_per_user
    FROM dim_experiment e
    LEFT JOIN orders_clean o
        ON e.customer_id = o.customer_id
       AND o.is_since_launch
       AND o.is_night
    GROUP BY e.experiment_group
)
SELECT
    f.assigned_users AS free_delivery_users,
    f.night_orders AS free_delivery_night_orders,
    f.night_ordering_users AS free_delivery_active_users,
    ROUND(f.night_orders_per_user, 6) AS free_delivery_orders_per_user,
    c.assigned_users AS control_users,
    c.night_orders AS control_night_orders,
    c.night_ordering_users AS control_active_users,
    ROUND(c.night_orders_per_user, 6) AS control_orders_per_user,
    ROUND(f.night_orders_per_user - c.night_orders_per_user, 6) AS abs_lift_orders_per_user,
    ROUND(100.0 * (f.night_orders_per_user / c.night_orders_per_user - 1.0), 4) AS pct_lift
FROM group_metrics f
CROSS JOIN group_metrics c
WHERE f.experiment_group = 'free_delivery'
  AND c.experiment_group = 'control';
